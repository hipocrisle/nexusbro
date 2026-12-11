//! Chunked HTTP Range updater download fallback for unstable CDN links.
//! Still delegates signature verification (Ed25519 minisign) and installation
//! directly to `tauri_plugin_updater::Update::install(&bytes)`.
use std::sync::{Mutex, OnceLock};
use std::time::Duration;
use tauri::{ipc::Channel, Manager, ResourceId, Webview};

const CHUNK_SIZE: u64 = 8 * 1024 * 1024; // 8 MiB per HTTP Range request
const MAX_PACKAGE_BYTES: u64 = 1024 * 1024 * 1024; // 1 GiB hard cap
const MAX_CHUNK_ATTEMPTS: usize = 6;

static DOWNLOADED: OnceLock<Mutex<Option<(ResourceId, Vec<u8>)>>> = OnceLock::new();

fn store() -> &'static Mutex<Option<(ResourceId, Vec<u8>)>> {
    DOWNLOADED.get_or_init(|| Mutex::new(None))
}

#[derive(Clone, serde::Serialize)]
#[serde(tag = "event", content = "data")]
pub enum ResumableProgress {
    Started {
        #[serde(rename = "contentLength")]
        content_length: u64,
    },
    Progress {
        #[serde(rename = "downloaded")]
        downloaded: u64,
        #[serde(rename = "total")]
        total: u64,
    },
    Finished,
}

fn parse_content_range_total(header: &str) -> Option<u64> {
    let (_, total_str) = header.trim().rsplit_once('/')?;
    if total_str == "*" {
        return None;
    }
    total_str.trim().parse::<u64>().ok()
}

#[tauri::command]
pub async fn app_download_update_resumable(
    webview: Webview,
    rid: ResourceId,
    on_event: Channel<ResumableProgress>,
) -> Result<(), String> {
    if webview.label() != "main" {
        return Err("Окно не имеет доступа к загрузке обновлений".into());
    }
    let update = webview
        .resources_table()
        .get::<tauri_plugin_updater::Update>(rid)
        .map_err(|e| format!("Не найдено обновление: {e}"))?;
    let url = update.download_url.to_string();
    drop(update);

    let client = reqwest::Client::builder()
        .connect_timeout(Duration::from_secs(20))
        .timeout(Duration::from_secs(120))
        .build()
        .map_err(|e| format!("Ошибка HTTP-клиента: {e}"))?;

    let mut buffer: Vec<u8> = Vec::new();
    let mut offset: u64 = 0;
    let mut total: Option<u64> = None;
    let mut started_sent = false;

    loop {
        if let Some(t) = total {
            if offset >= t {
                break;
            }
        }
        let range_end = match total {
            Some(t) => (offset + CHUNK_SIZE - 1).min(t - 1),
            None => offset + CHUNK_SIZE - 1,
        };
        let range_header = format!("bytes={offset}-{range_end}");

        let mut last_error = String::new();
        let mut chunk_ok = false;

        for attempt in 1..=MAX_CHUNK_ATTEMPTS {
            let attempt_res: Result<(Vec<u8>, Option<u64>, bool), String> = async {
                let mut resp = client
                    .get(url.as_str())
                    .header(reqwest::header::RANGE, &range_header)
                    .send()
                    .await
                    .map_err(|e| e.to_string())?;
                let status = resp.status();
                if status == reqwest::StatusCode::PARTIAL_CONTENT {
                    let parsed_total = resp
                        .headers()
                        .get(reqwest::header::CONTENT_RANGE)
                        .and_then(|v| v.to_str().ok())
                        .and_then(parse_content_range_total)
                        .ok_or_else(|| "Сервер не вернул Content-Range".to_string())?;
                    if parsed_total == 0 || parsed_total > MAX_PACKAGE_BYTES {
                        return Err("Некорректный размер пакета обновления".into());
                    }
                    let expected_end = (offset + CHUNK_SIZE - 1).min(parsed_total - 1);
                    let expected_len = (expected_end - offset + 1) as usize;
                    if !started_sent {
                        let _ = on_event.send(ResumableProgress::Started {
                            content_length: parsed_total,
                        });
                    }
                    let mut part = Vec::with_capacity(expected_len);
                    while let Some(bytes) = resp.chunk().await.map_err(|e| e.to_string())? {
                        if part.len() + bytes.len() > expected_len + 1024 {
                            return Err("Получен лишний объём данных в фрагменте".into());
                        }
                        part.extend_from_slice(&bytes);
                        let _ = on_event.send(ResumableProgress::Progress {
                            downloaded: offset + part.len() as u64,
                            total: parsed_total,
                        });
                    }
                    if part.len() != expected_len {
                        return Err(format!(
                            "Неполный фрагмент ({} из {} байт)",
                            part.len(),
                            expected_len
                        ));
                    }
                    Ok((part, Some(parsed_total), false))
                } else if status.is_success() && offset == 0 {
                    let cl = resp.content_length().unwrap_or(0);
                    if cl > MAX_PACKAGE_BYTES {
                        return Err("Некорректный размер пакета обновления".into());
                    }
                    if !started_sent && cl > 0 {
                        let _ = on_event.send(ResumableProgress::Started { content_length: cl });
                    }
                    let mut all = Vec::with_capacity(cl as usize);
                    while let Some(bytes) = resp.chunk().await.map_err(|e| e.to_string())? {
                        if (all.len() + bytes.len()) as u64 > MAX_PACKAGE_BYTES {
                            return Err("Превышен максимальный размер обновления".into());
                        }
                        all.extend_from_slice(&bytes);
                        let _ = on_event.send(ResumableProgress::Progress {
                            downloaded: all.len() as u64,
                            total: cl,
                        });
                    }
                    Ok((all, Some(cl), true))
                } else {
                    Err(format!("HTTP {status}"))
                }
            }
            .await;

            match attempt_res {
                Ok((part, parsed_total, full_download)) => {
                    if let Some(t) = parsed_total {
                        if total.is_none() && t > 0 {
                            total = Some(t);
                            buffer.reserve(t as usize);
                        }
                        started_sent = true;
                    }
                    buffer.extend_from_slice(&part);
                    offset = buffer.len() as u64;
                    chunk_ok = true;
                    if full_download {
                        total = Some(offset);
                    }
                    break;
                }
                Err(err) => {
                    last_error = err;
                    if attempt < MAX_CHUNK_ATTEMPTS {
                        tokio::time::sleep(Duration::from_millis(1500 * attempt as u64)).await;
                    }
                }
            }
        }

        if !chunk_ok {
            return Err(format!("Не удалось докачать фрагмент обновления: {last_error}"));
        }
    }

    let _ = on_event.send(ResumableProgress::Finished);
    *store().lock().map_err(|_| "Хранилище загрузки занято")? = Some((rid, buffer));
    Ok(())
}

#[tauri::command]
pub fn app_install_downloaded_update(webview: Webview, rid: ResourceId) -> Result<(), String> {
    if webview.label() != "main" {
        return Err("Окно не имеет доступа к установке обновлений".into());
    }
    let bytes = {
        let mut guard = store().lock().map_err(|_| "Хранилище загрузки занято")?;
        match guard.take() {
            Some((saved_rid, bytes)) if saved_rid == rid => bytes,
            other => {
                *guard = other;
                return Err("Скачанный пакет обновления не найден".into());
            }
        }
    };
    let update = webview
        .resources_table()
        .get::<tauri_plugin_updater::Update>(rid)
        .map_err(|e| format!("Не найдено обновление: {e}"))?;
    update
        .install(&bytes)
        .map_err(|e| format!("Ошибка проверки/установки обновления: {e}"))
}

#[cfg(test)]
mod tests {
    use super::parse_content_range_total;

    #[test]
    fn parses_content_range_total() {
        assert_eq!(
            parse_content_range_total("bytes 0-8388607/214085702"),
            Some(214085702)
        );
        assert_eq!(parse_content_range_total("bytes 0-10/*"), None);
        assert_eq!(parse_content_range_total("invalid"), None);
    }
}
