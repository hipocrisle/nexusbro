//! Engine-local browser CDP transport. No TCP, inherited capability or page API.
//! All CEF operations stay on the UI thread; these workers only handle private
//! NUL-delimited JSON files. Tickets expose result objects, never error payloads.
use serde_json::{json, Value};
use std::{
    collections::{BTreeMap, VecDeque},
    fs::File,
    io::{Read, Write},
    sync::{
        atomic::{AtomicBool, AtomicU64, Ordering},
        mpsc::{sync_channel, SyncSender},
        Arc, Condvar, Mutex, OnceLock,
    },
    time::{Duration, Instant},
};
use zeroize::Zeroizing;
const MAX_FRAME: usize = 4 * 1024 * 1024;
const MAX_PENDING: usize = 128;
const MAX_EVENTS: usize = 256;
const MAX_EVENT_BYTES: usize = 8 * 1024 * 1024;
const MAX_REPLY_BYTES: usize = 16 * 1024 * 1024;
const REQUEST_DEADLINE: Duration = Duration::from_secs(8);
const WRITE_DEADLINE: Duration = Duration::from_secs(3);
type Reply = Result<Value, &'static str>;
struct Pending {
    result: Mutex<Option<Reply>>,
    finished: AtomicBool,
    deadline: Instant,
    session: Option<String>,
}
#[derive(Default)]
struct State {
    pending: BTreeMap<u64, Arc<Pending>>,
    events: VecDeque<(Value, usize)>,
    event_bytes: usize,
    reply_bytes: BTreeMap<u64, usize>,
}
struct Shared {
    alive: AtomicBool,
    next: AtomicU64,
    state: Mutex<State>,
    wake: Condvar,
    writing: Mutex<Option<Instant>>,
    cancel: Mutex<Option<platform::Cancel>>,
}
impl Shared {
    fn fail(&self, reason: &'static str) {
        if !self.alive.swap(false, Ordering::SeqCst) {
            return;
        }
        if let Ok(state) = self.state.lock() {
            for pending in state.pending.values() {
                if let Ok(mut result) = pending.result.lock() {
                    if !pending.finished.load(Ordering::Acquire) {
                        *result = Some(Err(reason));
                        pending.finished.store(true, Ordering::Release);
                    }
                }
            }
        }
        self.wake.notify_all();
        if let Ok(cancel) = self.cancel.lock() {
            if let Some(cancel) = cancel.as_ref() {
                cancel.cancel();
            }
        }
    }
    fn remove(&self, id: u64) {
        if let Ok(mut state) = self.state.lock() {
            state.pending.remove(&id);
            state.reply_bytes.remove(&id);
        }
        self.wake.notify_all();
    }
}
struct WriteJob {
    bytes: Zeroizing<Vec<u8>>,
    deadline: Instant,
}
pub struct Ticket {
    id: u64,
    pending: Arc<Pending>,
    shared: Arc<Shared>,
    consumed: AtomicBool,
}
impl Ticket {
    pub fn poll(&self) -> Option<Reply> {
        if self.consumed.load(Ordering::Acquire) {
            return None;
        }
        if Instant::now() >= self.pending.deadline && !self.pending.finished.load(Ordering::Acquire)
        {
            self.shared.fail("private_pipe_deadline");
        }
        let (result, poisoned) = match self.pending.result.lock().ok() {
            Some(mut result) => (result.take(), false),
            None => (Some(Err("private_pipe_state_unavailable")), true),
        };
        if poisoned {
            self.shared.fail("private_pipe_state_unavailable");
        }
        if result.is_some() {
            self.consumed.store(true, Ordering::Release);
            self.shared.remove(self.id);
        }
        result
    }
}
impl Drop for Ticket {
    fn drop(&mut self) {
        self.shared.remove(self.id);
    }
}
pub struct Controller {
    shared: Arc<Shared>,
    writer: SyncSender<WriteJob>,
    switches: platform::Switches,
    // Static owner keeps BOTH frontend peers open even when a failed worker
    // returns. Transport failure must not inject EOF into a still-live CEF.
    _input: File,
    _output: File,
}
impl Controller {
    pub fn alive(&self) -> bool {
        self.shared.alive.load(Ordering::Acquire)
    }
    pub fn send(
        &self,
        method: &str,
        params: Value,
        session: Option<&str>,
    ) -> Result<Ticket, &'static str> {
        if !self.alive() {
            return Err("private_pipe_unavailable");
        }
        if method.is_empty()
            || method.len() > 128
            || !method
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b == b'.')
            || !params.is_object()
            || session.is_some_and(|s| {
                s.is_empty()
                    || s.len() > 128
                    || !s
                        .bytes()
                        .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_'))
            })
        {
            return Err("private_pipe_request_invalid");
        }
        let id = self
            .shared
            .next
            .fetch_update(Ordering::Relaxed, Ordering::Relaxed, |id| {
                (id < i32::MAX as u64).then(|| id + 1)
            })
            .map_err(|_| {
                self.shared.fail("private_pipe_id_exhausted");
                "private_pipe_id_exhausted"
            })?;
        let mut message = json!({"id":id,"method":method,"params":params});
        if let Some(session) = session {
            message["sessionId"] = session.into();
        }
        let mut bytes = Zeroizing::new(
            serde_json::to_vec(&message).map_err(|_| "private_pipe_request_invalid")?,
        );
        if bytes.len() > MAX_FRAME {
            return Err("private_pipe_request_too_large");
        }
        bytes.push(0);
        let deadline = Instant::now() + REQUEST_DEADLINE;
        let pending = Arc::new(Pending {
            result: Mutex::new(None),
            finished: AtomicBool::new(false),
            deadline,
            session: session.map(str::to_owned),
        });
        {
            let mut state = self
                .shared
                .state
                .lock()
                .map_err(|_| "private_pipe_state_unavailable")?;
            if !self.alive() {
                return Err("private_pipe_unavailable");
            }
            if state.pending.len() >= MAX_PENDING {
                drop(state);
                self.shared.fail("private_pipe_pending_capacity");
                return Err("private_pipe_pending_capacity");
            }
            state.pending.insert(id, pending.clone());
        }
        if self.writer.try_send(WriteJob { bytes, deadline }).is_err() {
            self.shared.fail("private_pipe_write_queue");
            self.shared.remove(id);
            return Err("private_pipe_write_queue");
        }
        self.shared.wake.notify_all();
        Ok(Ticket {
            id,
            pending,
            shared: self.shared.clone(),
            consumed: AtomicBool::new(false),
        })
    }
    pub fn take_events(&self, max: usize) -> Vec<Value> {
        let Some(mut state) = self.shared.state.lock().ok() else {
            self.shared.fail("private_pipe_state_unavailable");
            return Vec::new();
        };
        let mut events = Vec::new();
        for _ in 0..max.min(MAX_EVENTS) {
            let Some((event, bytes)) = state.events.pop_front() else {
                break;
            };
            state.event_bytes = state.event_bytes.saturating_sub(bytes);
            events.push(event);
        }
        events
    }
}
static PREPARED: OnceLock<Result<Arc<Controller>, &'static str>> = OnceLock::new();
pub fn controller() -> Option<Arc<Controller>> {
    PREPARED.get()?.as_ref().ok().cloned()
}
/// Must run in this CEF browser process, before initialize(), with an immutable
/// custom timezone. Never creates a capability in Tauri or a renderer process.
pub fn prepare() -> Result<(), &'static str> {
    if !std::env::args().any(|a| a == "--nb-dvizhok")
        || std::env::args().any(|a| a.starts_with("--type="))
    {
        return Err("private_pipe_wrong_process");
    }
    if !crate::cef_timezone::desired().is_ok_and(|zone| !zone.is_empty()) {
        return Err("private_pipe_not_required");
    }
    PREPARED
        .get_or_init(create)
        .as_ref()
        .map(|_| ())
        .map_err(|reason| *reason)
}
pub fn apply_command_line(command: &mut cef::CommandLine) {
    use cef::ImplCommandLine;
    if let Some(controller) = controller().filter(|c| c.alive()) {
        command.append_switch(Some(&cef::CefString::from("remote-debugging-pipe")));
        if let Some(value) = controller.switches.handles() {
            command.append_switch_with_value(
                Some(&cef::CefString::from("remote-debugging-io-pipes")),
                Some(&cef::CefString::from(value.as_str())),
            );
        }
    }
}
fn create() -> Result<Arc<Controller>, &'static str> {
    let pipes = platform::pipes().map_err(|_| "private_pipe_setup_failed")?;
    let shared = Arc::new(Shared {
        alive: AtomicBool::new(true),
        next: AtomicU64::new(1),
        state: Mutex::new(State::default()),
        wake: Condvar::new(),
        writing: Mutex::new(None),
        cancel: Mutex::new(None),
    });
    let (writer, incoming) = sync_channel::<WriteJob>(MAX_PENDING);
    let (ready_tx, ready_rx) = sync_channel(1);
    let input_hold = pipes.input;
    let output_hold = pipes.output;
    let mut output = output_hold
        .try_clone()
        .map_err(|_| "private_pipe_setup_failed")?;
    let input = input_hold
        .try_clone()
        .map_err(|_| "private_pipe_setup_failed")?;
    let write_shared = shared.clone();
    if std::thread::Builder::new()
        .name("private-cdp-write".into())
        .spawn(move || {
            let cancel = match platform::Cancel::current() {
                Ok(cancel) => cancel,
                Err(_) => {
                    let _ = ready_tx.send(false);
                    write_shared.fail("private_pipe_writer_unavailable");
                    return;
                }
            };
            if let Ok(mut slot) = write_shared.cancel.lock() {
                *slot = Some(cancel);
            } else {
                let _ = ready_tx.send(false);
                return;
            }
            let _ = ready_tx.send(true);
            while let Ok(job) = incoming.recv() {
                if !write_shared.alive.load(Ordering::Acquire) {
                    break;
                }
                let deadline = job.deadline.min(Instant::now() + WRITE_DEADLINE);
                if let Ok(mut active) = write_shared.writing.lock() {
                    *active = Some(deadline);
                }
                write_shared.wake.notify_all();
                let result =
                    platform::write_frame(&mut output, &job.bytes, deadline, &write_shared.alive);
                if let Ok(mut active) = write_shared.writing.lock() {
                    *active = None;
                }
                write_shared.wake.notify_all();
                if result.is_err() {
                    write_shared.fail("private_pipe_write_failed");
                    break;
                }
            }
        })
        .is_err()
    {
        return Err("private_pipe_writer_unavailable");
    }
    if ready_rx.recv_timeout(Duration::from_secs(1)) != Ok(true) {
        shared.fail("private_pipe_writer_unavailable");
        return Err("private_pipe_writer_unavailable");
    }
    let read_shared = shared.clone();
    if std::thread::Builder::new()
        .name("private-cdp-read".into())
        .spawn(move || read_loop(input, read_shared))
        .is_err()
    {
        shared.fail("private_pipe_reader_unavailable");
        return Err("private_pipe_reader_unavailable");
    }
    let clock_shared = shared.clone();
    if std::thread::Builder::new()
        .name("private-cdp-deadline".into())
        .spawn(move || deadline_loop(clock_shared))
        .is_err()
    {
        shared.fail("private_pipe_clock_unavailable");
        return Err("private_pipe_clock_unavailable");
    }
    let switches = pipes.backend.transfer();
    Ok(Arc::new(Controller {
        shared,
        writer,
        switches,
        _input: input_hold,
        _output: output_hold,
    }))
}
fn deadline_loop(shared: Arc<Shared>) {
    while shared.alive.load(Ordering::Acquire) {
        let Some(state) = shared.state.lock().ok() else {
            shared.fail("private_pipe_state_unavailable");
            return;
        };
        let pending = state
            .pending
            .values()
            .any(|pending| !pending.finished.load(Ordering::Acquire));
        let writing = shared.writing.lock().ok().and_then(|writing| *writing);
        let expired = state.pending.values().any(|pending| {
            !pending.finished.load(Ordering::Acquire) && Instant::now() >= pending.deadline
        }) || writing.is_some_and(|deadline| Instant::now() >= deadline);
        if expired {
            drop(state);
            shared.fail("private_pipe_deadline");
            return;
        }
        if pending || writing.is_some() {
            let _ = shared.wake.wait_timeout(state, Duration::from_millis(50));
        } else {
            drop(shared.wake.wait(state));
        }
    }
}
fn read_loop(mut input: File, shared: Arc<Shared>) {
    let mut chunk = [0u8; 8192];
    let mut frame = Zeroizing::new(Vec::new());
    while shared.alive.load(Ordering::Acquire) {
        let count = match input.read(&mut chunk) {
            Ok(0) => {
                shared.fail("private_pipe_closed");
                return;
            }
            Err(error) if error.kind() == std::io::ErrorKind::Interrupted => continue,
            Err(_) => {
                shared.fail("private_pipe_closed");
                return;
            }
            Ok(count) => count,
        };
        for byte in &chunk[..count] {
            if *byte == 0 {
                if frame.is_empty() {
                    shared.fail("private_pipe_frame_invalid");
                    return;
                }
                let value = match serde_json::from_slice::<Value>(&frame) {
                    Ok(value) => value,
                    Err(_) => {
                        shared.fail("private_pipe_frame_invalid");
                        return;
                    }
                };
                if !receive(&shared, value, frame.len()) {
                    return;
                }
                frame.clear();
            } else {
                if frame.len() >= MAX_FRAME {
                    shared.fail("private_pipe_frame_too_large");
                    return;
                }
                frame.push(*byte);
            }
        }
    }
}
fn receive(shared: &Shared, value: Value, bytes: usize) -> bool {
    let Some(object) = value.as_object() else {
        shared.fail("private_pipe_frame_invalid");
        return false;
    };
    let Some(mut state) = shared.state.lock().ok() else {
        shared.fail("private_pipe_state_unavailable");
        return false;
    };
    if let Some(raw) = object.get("id") {
        let Some(id) = raw.as_u64().filter(|id| *id > 0 && *id <= i32::MAX as u64) else {
            drop(state);
            shared.fail("private_pipe_response_invalid");
            return false;
        };
        let Some(pending) = state.pending.get(&id).cloned() else {
            return true;
        }; // cancelled ticket; never reused IDs
        if object.get("sessionId").and_then(Value::as_str) != pending.session.as_deref() {
            drop(state);
            shared.fail("private_pipe_response_binding");
            return false;
        }
        if pending.finished.load(Ordering::Acquire) {
            drop(state);
            shared.fail("private_pipe_duplicate_response");
            return false;
        }
        let result = if object.contains_key("error") {
            Err("private_pipe_command_rejected")
        } else {
            match object.get("result") {
                Some(result) => Ok(result.clone()),
                None => {
                    drop(state);
                    shared.fail("private_pipe_response_invalid");
                    return false;
                }
            }
        };
        if state
            .reply_bytes
            .values()
            .sum::<usize>()
            .checked_add(bytes)
            .is_none_or(|total| total > MAX_REPLY_BYTES)
        {
            drop(state);
            shared.fail("private_pipe_reply_capacity");
            return false;
        }
        state.reply_bytes.insert(id, bytes);
        if let Ok(mut reply) = pending.result.lock() {
            *reply = Some(result);
            pending.finished.store(true, Ordering::Release);
        }
        shared.wake.notify_all();
    } else {
        if !object
            .get("method")
            .and_then(Value::as_str)
            .is_some_and(|method| !method.is_empty() && method.len() <= 128)
        {
            drop(state);
            shared.fail("private_pipe_event_invalid");
            return false;
        }
        if state.events.len() >= MAX_EVENTS
            || state
                .event_bytes
                .checked_add(bytes)
                .is_none_or(|total| total > MAX_EVENT_BYTES)
        {
            drop(state);
            shared.fail("private_pipe_event_capacity");
            return false;
        }
        state.event_bytes += bytes;
        state.events.push_back((value, bytes));
    }
    true
}

#[cfg(target_os = "linux")]
mod platform {
    use super::*;
    use std::os::fd::{AsRawFd, FromRawFd, IntoRawFd, OwnedFd};
    pub struct Backend {
        input: OwnedFd,
        output: OwnedFd,
    }
    pub struct Switches;
    impl Switches {
        pub fn handles(&self) -> Option<String> {
            None
        }
    }
    impl Backend {
        pub fn transfer(self) -> Switches {
            let _ = self.input.into_raw_fd();
            let _ = self.output.into_raw_fd();
            Switches
        }
    }
    pub struct Pipes {
        pub input: File,
        pub output: File,
        pub backend: Backend,
    }
    fn free(fd: i32) -> bool {
        unsafe {
            libc::fcntl(fd, libc::F_GETFD) < 0
                && std::io::Error::last_os_error().raw_os_error() == Some(libc::EBADF)
        }
    }
    fn high(fd: &OwnedFd) -> std::io::Result<OwnedFd> {
        let copy = unsafe { libc::fcntl(fd.as_raw_fd(), libc::F_DUPFD_CLOEXEC, 10) };
        if copy < 0 {
            Err(std::io::Error::last_os_error())
        } else {
            Ok(unsafe { OwnedFd::from_raw_fd(copy) })
        }
    }
    fn pair() -> std::io::Result<(OwnedFd, OwnedFd)> {
        let mut fds = [-1; 2];
        if unsafe { libc::pipe2(fds.as_mut_ptr(), libc::O_CLOEXEC) } != 0 {
            return Err(std::io::Error::last_os_error());
        }
        let read = unsafe { OwnedFd::from_raw_fd(fds[0]) };
        let write = unsafe { OwnedFd::from_raw_fd(fds[1]) };
        // Move EVERY newly created endpoint away from CEF's reserved slots.
        Ok((high(&read)?, high(&write)?))
    }
    fn reserve(source: &OwnedFd, wanted: i32) -> std::io::Result<OwnedFd> {
        // F_DUPFD is atomic and NEVER overwrites an occupied descriptor. If a
        // concurrent opener claimed this slot, refuse rather than using dup2.
        let fd = unsafe { libc::fcntl(source.as_raw_fd(), libc::F_DUPFD_CLOEXEC, wanted) };
        if fd < 0 {
            return Err(std::io::Error::last_os_error());
        }
        let owned = unsafe { OwnedFd::from_raw_fd(fd) };
        if fd != wanted {
            return Err(std::io::Error::other("reserved descriptor occupied"));
        }
        Ok(owned)
    }
    pub fn pipes() -> std::io::Result<Pipes> {
        if !free(3) || !free(4) {
            return Err(std::io::Error::other("reserved descriptor occupied"));
        }
        let (backend_read, frontend_write) = pair()?;
        let (frontend_read, backend_write) = pair()?;
        let input = reserve(&backend_read, 3)?;
        let output = reserve(&backend_write, 4)?;
        let flags = unsafe { libc::fcntl(frontend_write.as_raw_fd(), libc::F_GETFL) };
        if flags < 0
            || unsafe {
                libc::fcntl(
                    frontend_write.as_raw_fd(),
                    libc::F_SETFL,
                    flags | libc::O_NONBLOCK,
                )
            } != 0
        {
            return Err(std::io::Error::last_os_error());
        }
        Ok(Pipes {
            input: File::from(frontend_read),
            output: File::from(frontend_write),
            backend: Backend { input, output },
        })
    }
    pub struct Cancel;
    impl Cancel {
        pub fn current() -> std::io::Result<Self> {
            Ok(Self)
        }
        pub fn cancel(&self) {}
    }
    pub fn write_frame(
        file: &mut File,
        bytes: &[u8],
        deadline: Instant,
        alive: &AtomicBool,
    ) -> std::io::Result<()> {
        let mut offset = 0;
        while offset < bytes.len() {
            if !alive.load(Ordering::Acquire) || Instant::now() >= deadline {
                return Err(std::io::Error::new(
                    std::io::ErrorKind::TimedOut,
                    "private write deadline",
                ));
            }
            match file.write(&bytes[offset..]) {
                Ok(0) => return Err(std::io::Error::from(std::io::ErrorKind::WriteZero)),
                Ok(count) => offset += count,
                Err(error) if error.kind() == std::io::ErrorKind::WouldBlock => {
                    std::thread::sleep(Duration::from_millis(2))
                }
                Err(error) if error.kind() == std::io::ErrorKind::Interrupted => {}
                Err(error) => return Err(error),
            }
        }
        Ok(())
    }
    #[cfg(test)]
    mod tests {
        use super::*;
        #[test]
        fn reservation_never_overwrites_an_occupied_owned_descriptor() {
            let (occupied, _keep_writer) = pair().unwrap();
            let (source, _source_writer) = pair().unwrap();
            let flags = unsafe { libc::fcntl(occupied.as_raw_fd(), libc::F_GETFD) };
            assert_ne!(flags & libc::FD_CLOEXEC, 0);
            let mut before: libc::stat = unsafe { std::mem::zeroed() };
            assert_eq!(unsafe { libc::fstat(occupied.as_raw_fd(), &mut before) }, 0);
            assert!(reserve(&source, occupied.as_raw_fd()).is_err());
            let mut after: libc::stat = unsafe { std::mem::zeroed() };
            assert_eq!(unsafe { libc::fstat(occupied.as_raw_fd(), &mut after) }, 0);
            assert_eq!((before.st_dev, before.st_ino), (after.st_dev, after.st_ino));
            assert!(occupied.as_raw_fd() >= 10 && source.as_raw_fd() >= 10);
        }
        #[test]
        fn blocked_private_writer_obeys_deadline_without_a_reader() {
            let (_keep_backend_read, output) = pair().unwrap();
            let flags = unsafe { libc::fcntl(output.as_raw_fd(), libc::F_GETFL) };
            assert_eq!(
                unsafe { libc::fcntl(output.as_raw_fd(), libc::F_SETFL, flags | libc::O_NONBLOCK) },
                0
            );
            let mut file = File::from(output);
            let start = Instant::now();
            let result = write_frame(
                &mut file,
                &vec![0u8; 1024 * 1024],
                start + Duration::from_millis(50),
                &AtomicBool::new(true),
            );
            assert_eq!(result.unwrap_err().kind(), std::io::ErrorKind::TimedOut);
            assert!(start.elapsed() < Duration::from_secs(2));
        }
    }
}
#[cfg(target_os = "windows")]
mod platform {
    use super::*;
    use std::{
        ffi::c_void,
        os::windows::io::{AsRawHandle, FromRawHandle, IntoRawHandle, OwnedHandle},
    };
    type Handle = *mut c_void;
    #[link(name = "kernel32")]
    extern "system" {
        fn CreatePipe(
            read: *mut Handle,
            write: *mut Handle,
            attributes: *mut c_void,
            size: u32,
        ) -> i32;
        fn GetCurrentProcess() -> Handle;
        fn GetCurrentThread() -> Handle;
        fn DuplicateHandle(
            source_process: Handle,
            source: Handle,
            target_process: Handle,
            target: *mut Handle,
            access: u32,
            inherit: i32,
            options: u32,
        ) -> i32;
        fn CancelSynchronousIo(thread: Handle) -> i32;
    }
    fn pair() -> std::io::Result<(OwnedHandle, OwnedHandle)> {
        let mut read = std::ptr::null_mut();
        let mut write = std::ptr::null_mut();
        // NULL SECURITY_ATTRIBUTES => both handles are NON-INHERITABLE. CEF
        // browser code consumes them in this same process, never via exec/env.
        if unsafe { CreatePipe(&mut read, &mut write, std::ptr::null_mut(), 0) } == 0 {
            return Err(std::io::Error::last_os_error());
        }
        Ok(unsafe {
            (
                OwnedHandle::from_raw_handle(read),
                OwnedHandle::from_raw_handle(write),
            )
        })
    }
    pub struct Backend {
        input: OwnedHandle,
        output: OwnedHandle,
    }
    pub struct Switches {
        input: u32,
        output: u32,
    }
    impl Switches {
        pub fn handles(&self) -> Option<String> {
            Some(format!("{},{}", self.input, self.output))
        }
    }
    impl Backend {
        pub fn transfer(self) -> Switches {
            Switches {
                input: self.input.into_raw_handle() as usize as u32,
                output: self.output.into_raw_handle() as usize as u32,
            }
        }
    }
    pub struct Pipes {
        pub input: File,
        pub output: File,
        pub backend: Backend,
    }
    pub fn pipes() -> std::io::Result<Pipes> {
        let (backend_read, frontend_write) = pair()?;
        let (frontend_read, backend_write) = pair()?;
        if u32::try_from(backend_read.as_raw_handle() as usize).is_err()
            || u32::try_from(backend_write.as_raw_handle() as usize).is_err()
        {
            return Err(std::io::Error::other("backend handle not uint32"));
        }
        Ok(Pipes {
            input: File::from(frontend_read),
            output: File::from(frontend_write),
            backend: Backend {
                input: backend_read,
                output: backend_write,
            },
        })
    }
    pub struct Cancel(OwnedHandle);
    impl Cancel {
        pub fn current() -> std::io::Result<Self> {
            let mut handle = std::ptr::null_mut();
            let process = unsafe { GetCurrentProcess() };
            if unsafe {
                DuplicateHandle(process, GetCurrentThread(), process, &mut handle, 0, 0, 2)
            } == 0
            {
                return Err(std::io::Error::last_os_error());
            }
            Ok(Self(unsafe { OwnedHandle::from_raw_handle(handle) }))
        }
        pub fn cancel(&self) {
            unsafe {
                let _ = CancelSynchronousIo(self.0.as_raw_handle());
            }
        }
    }
    pub fn write_frame(
        file: &mut File,
        bytes: &[u8],
        deadline: Instant,
        alive: &AtomicBool,
    ) -> std::io::Result<()> {
        for chunk in bytes.chunks(16384) {
            if !alive.load(Ordering::Acquire) || Instant::now() >= deadline {
                return Err(std::io::Error::new(
                    std::io::ErrorKind::TimedOut,
                    "private write deadline",
                ));
            }
            // A dedicated deadline worker cancels any synchronous kernel write
            // on this pinned writer thread. Never block the CEF UI thread.
            file.write_all(chunk)?;
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn shared() -> Arc<Shared> {
        Arc::new(Shared {
            alive: AtomicBool::new(true),
            next: AtomicU64::new(1),
            state: Mutex::new(State::default()),
            wake: Condvar::new(),
            writing: Mutex::new(None),
            cancel: Mutex::new(None),
        })
    }
    fn ticket(shared: &Arc<Shared>, id: u64, session: Option<&str>, deadline: Instant) -> Ticket {
        let pending = Arc::new(Pending {
            result: Mutex::new(None),
            finished: AtomicBool::new(false),
            deadline,
            session: session.map(str::to_owned),
        });
        shared
            .state
            .lock()
            .unwrap()
            .pending
            .insert(id, pending.clone());
        Ticket {
            id,
            pending,
            shared: shared.clone(),
            consumed: AtomicBool::new(false),
        }
    }
    #[test]
    fn response_results_preserve_exact_binding_and_never_expose_error_payload() {
        let state = shared();
        let result = ticket(
            &state,
            1,
            Some("owned-session"),
            Instant::now() + REQUEST_DEADLINE,
        );
        assert!(receive(
            &state,
            json!({"id":1,"sessionId":"owned-session","result":{"ok":true}}),
            64
        ));
        assert_eq!(result.poll().unwrap().unwrap(), json!({"ok":true}));
        assert!(result.poll().is_none());
        let error = ticket(&state, 2, None, Instant::now() + REQUEST_DEADLINE);
        assert!(receive(
            &state,
            json!({"id":2,"error":{"message":"never-output-private-fixture"}}),
            64
        ));
        assert_eq!(error.poll(), Some(Err("private_pipe_command_rejected")));
    }
    #[test]
    fn crossed_session_fails_all_pending_instead_of_granting_wrong_target() {
        let state = shared();
        let first = ticket(&state, 1, Some("owned"), Instant::now() + REQUEST_DEADLINE);
        let other = ticket(&state, 2, None, Instant::now() + REQUEST_DEADLINE);
        assert!(!receive(
            &state,
            json!({"id":1,"sessionId":"foreign","result":{}}),
            64
        ));
        assert!(!state.alive.load(Ordering::Acquire));
        assert_eq!(first.poll(), Some(Err("private_pipe_response_binding")));
        assert_eq!(other.poll(), Some(Err("private_pipe_response_binding")));
    }
    #[test]
    fn target_event_overflow_is_fatal_not_a_silent_lost_attach() {
        let state = shared();
        let pending = ticket(&state, 1, None, Instant::now() + REQUEST_DEADLINE);
        for _ in 0..MAX_EVENTS {
            assert!(receive(
                &state,
                json!({"method":"Target.attachedToTarget","params":{}}),
                64
            ));
        }
        assert!(!receive(
            &state,
            json!({"method":"Target.attachedToTarget","params":{}}),
            64
        ));
        assert_eq!(pending.poll(), Some(Err("private_pipe_event_capacity")));
    }
    #[cfg(target_os = "linux")]
    #[test]
    fn real_private_reader_accepts_fragmented_nul_frames_without_any_tcp_socket() {
        use std::os::fd::{FromRawFd, IntoRawFd};
        let (reader, mut peer) = std::os::unix::net::UnixStream::pair().unwrap();
        let input = unsafe { File::from_raw_fd(reader.into_raw_fd()) };
        let state = shared();
        let pending = ticket(&state, 1, None, Instant::now() + REQUEST_DEADLINE);
        let worker = state.clone();
        let thread = std::thread::spawn(move || read_loop(input, worker));
        peer.write_all(br#"{"id":1,"res"#).unwrap();
        peer.write_all(b"ult\":{\"ok\":true}}\0").unwrap();
        let deadline = Instant::now() + Duration::from_secs(2);
        while !pending.pending.finished.load(Ordering::Acquire) && Instant::now() < deadline {
            std::thread::sleep(Duration::from_millis(1));
        }
        assert_eq!(pending.poll(), Some(Ok(json!({"ok":true}))));
        peer.write_all(b"{\"method\":\"Target.attachedToTarget\",\"params\":{}}\0")
            .unwrap();
        while state.state.lock().unwrap().events.is_empty() && Instant::now() < deadline {
            std::thread::sleep(Duration::from_millis(1));
        }
        assert_eq!(state.state.lock().unwrap().events.len(), 1);
        drop(peer);
        thread.join().unwrap();
        assert!(!state.alive.load(Ordering::Acquire));
    }
    #[test]
    fn expired_or_cancelled_tickets_cannot_later_become_success() {
        let state = shared();
        let expired = ticket(&state, 1, None, Instant::now() - Duration::from_secs(1));
        assert_eq!(expired.poll(), Some(Err("private_pipe_deadline")));
        let state = shared();
        drop(ticket(&state, 1, None, Instant::now() + REQUEST_DEADLINE));
        assert!(receive(&state, json!({"id":1,"result":{}}), 64));
        assert!(state.state.lock().unwrap().pending.is_empty());
    }
}
