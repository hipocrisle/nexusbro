# CI-only CEF popup transport control

This standalone binary contains no NexusBro bootstrap, private controller, cookie
transfer, navigation interception, or URL replay. It uses CEF 156.4 and creates a
native Chrome parent plus two Chrome children sharing its RequestContext. Popup
creation retains the original CEF popup and only supplies a Chrome child surface
and client. `--probe-top-level` provides the top-level control for the same flow.

Build only in disposable GitHub runners, using the existing package's CEF SDK:

```
CEF_PATH=/path/to/cef-sdk cargo build --release --manifest-path tests/cef_popup_probe/Cargo.toml
```

Place the driver alongside the extracted CEF runtime (or configure platform
loader search paths), then run the existing private-pipe diagnostic:

```
python tests/gui/devtools_pipe_probe.py --exe /path/to/cef-popup-probe --cef /path/to/runtime --out /path/to/fresh-result --standalone-driver --popup-pause --direct-page --early-other --queue-page-resume --channel-probe
```

Repeat with `--driver-top-level` and a different fresh output directory for the
control. Native `native-style.log` records actual `BrowserHost.runtime_style`
checks and browser lifetime IDs only, never URLs, plan keys, cookies or payloads.
The script's default existing app path and two-root assumptions remain unchanged.
The native driver refuses to run outside GITHUB_ACTIONS=true. Its lifetime is
bounded to 60 seconds plus five seconds for actual browser close callbacks.
A diagnostic result is not a product acceptance or release approval.
