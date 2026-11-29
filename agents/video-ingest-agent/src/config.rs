//! Чтение конфигурации агента из переменных окружения.
//!
//! В отличие от Spring Boot здесь нет автоматического binding в объект:
//! каждую переменную читаем и преобразуем явно.

use std::{env, net::SocketAddr, path::PathBuf, time::Duration};

use anyhow::{Context, Result};

/// Неизменяемая после старта конфигурация процесса.
///
/// `Clone` нужен, чтобы безопасно передавать копию конфигурации в async-задачи.
/// `Debug` удобен при диагностике, но весь объект не следует логировать:
/// `api_token` является секретом.
#[derive(Clone, Debug)]
pub struct Config {
    /// Адрес HTTP-сервера в формате `IP:port`.
    pub bind: SocketAddr,
    /// Стабильное имя данного media-node.
    pub agent_id: String,
    /// Выбранная политика HTTP-аутентификации.
    pub auth_mode: AuthMode,
    /// Отсутствует только в явно выбранном legacy-режиме.
    pub api_token: Option<String>,
    /// Корень для HLS-плейлистов и сегментов.
    pub data_dir: PathBuf,
    /// Имя или полный путь к исполняемому файлу FFmpeg.
    pub ffmpeg_bin: String,
    /// Имя или полный путь к ffprobe.
    pub ffprobe_bin: String,
    /// Максимальное время предварительной проверки RTSP.
    pub probe_timeout: Duration,
    /// Максимальное ожидание первого подтверждения обработки кадров FFmpeg.
    pub ready_timeout: Duration,
    /// Максимальное ожидание доступности опубликованного RTSP-output.
    pub output_ready_timeout: Duration,
    /// Отдельные учётные данные только для ffprobe published RTSP output.
    /// Не логировать значения; пара отсутствует в legacy deployments.
    pub output_probe_host: Option<String>,
    pub output_probe_username: Option<String>,
    pub output_probe_password: Option<String>,
    /// Интервал повторной проверки RTSP-output после успешного запуска.
    pub output_health_interval: Duration,
    /// Максимальное время без продвижения output timestamp после запуска.
    pub output_stall_timeout: Duration,
    /// Максимальное количество одновременно зарегистрированных pipeline.
    pub max_pipelines: usize,
    /// Максимальное количество одновременно работающих ffprobe.
    pub max_concurrent_probes: usize,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum AuthMode {
    Required,
    Legacy,
}

impl Config {
    pub fn from_env() -> Result<Self> {
        let auth_mode_env = match env::var("AGENT_AUTH_MODE") {
            Ok(mode) => Some(mode),
            Err(env::VarError::NotPresent) => None,
            Err(_) => anyhow::bail!("AGENT_AUTH_MODE must be valid UTF-8"),
        };
        let (auth_mode, api_token) = parse_auth_config(
            auth_mode_env.as_deref(),
            match env::var("AGENT_API_TOKEN") {
                Ok(token) => Some(token),
                Err(env::VarError::NotPresent) => None,
                Err(_) => anyhow::bail!("AGENT_API_TOKEN must be valid UTF-8"),
            },
        )?;

        // `unwrap_or_else` вычисляет значение по умолчанию только тогда,
        // когда переменная отсутствует. `.into()` преобразует &str в String.
        let bind = env::var("AGENT_BIND")
            .unwrap_or_else(|_| "127.0.0.1:8098".into())
            // Rust выводит требуемый тип `SocketAddr` из поля `bind` ниже.
            .parse()
            // `context` добавляет понятное описание к исходной ошибке.
            .context("AGENT_BIND must be a valid socket address")?;

        let probe_timeout_seconds = env::var("AGENT_PROBE_TIMEOUT_SECONDS")
            .unwrap_or_else(|_| "15".into())
            .parse::<u64>()
            .context("AGENT_PROBE_TIMEOUT_SECONDS must be an integer")?;

        let ready_timeout_seconds = env::var("AGENT_READY_TIMEOUT_SECONDS")
            .unwrap_or_else(|_| "30".into())
            .parse::<u64>()
            .context("AGENT_READY_TIMEOUT_SECONDS must be an integer")?;

        let output_stall_timeout_seconds = env::var("AGENT_OUTPUT_STALL_TIMEOUT_SECONDS")
            .unwrap_or_else(|_| "15".into())
            .parse::<u64>()
            .context("AGENT_OUTPUT_STALL_TIMEOUT_SECONDS must be an integer")?;

        let output_ready_timeout_seconds = env::var("AGENT_OUTPUT_READY_TIMEOUT_SECONDS")
            .unwrap_or_else(|_| "15".into())
            .parse::<u64>()
            .context("AGENT_OUTPUT_READY_TIMEOUT_SECONDS must be an integer")?;

        let output_health_interval_seconds = env::var("AGENT_OUTPUT_HEALTH_INTERVAL_SECONDS")
            .unwrap_or_else(|_| "15".into())
            .parse::<u64>()
            .context("AGENT_OUTPUT_HEALTH_INTERVAL_SECONDS must be an integer")?;

        let output_probe_host = optional_env("AGENT_OUTPUT_PROBE_HOST")?;
        let output_probe_username = optional_env("AGENT_OUTPUT_PROBE_USERNAME")?;
        let output_probe_password = optional_env("AGENT_OUTPUT_PROBE_PASSWORD")?;
        let probe_values = [
            output_probe_host.as_deref(),
            output_probe_username.as_deref(),
            output_probe_password.as_deref(),
        ];
        if probe_values.iter().any(|value| value == &Some(""))
            || probe_values.iter().any(|value| value.is_some())
                && probe_values.iter().any(|value| value.is_none())
        {
            anyhow::bail!("AGENT_OUTPUT_PROBE_HOST, AGENT_OUTPUT_PROBE_USERNAME, and AGENT_OUTPUT_PROBE_PASSWORD must be set together and non-empty");
        }

        let max_pipelines = env::var("AGENT_MAX_PIPELINES")
            .unwrap_or_else(|_| "8".into())
            .parse::<usize>()
            .context("AGENT_MAX_PIPELINES must be an integer")?;

        let max_concurrent_probes = env::var("AGENT_MAX_CONCURRENT_PROBES")
            .unwrap_or_else(|_| "4".into())
            .parse::<usize>()
            .context("AGENT_MAX_CONCURRENT_PROBES must be an integer")?;

        if output_ready_timeout_seconds == 0 {
            anyhow::bail!("AGENT_OUTPUT_READY_TIMEOUT_SECONDS must be positive");
        }
        if output_health_interval_seconds == 0 {
            anyhow::bail!("AGENT_OUTPUT_HEALTH_INTERVAL_SECONDS must be positive");
        }
        if output_stall_timeout_seconds == 0 {
            anyhow::bail!("AGENT_OUTPUT_STALL_TIMEOUT_SECONDS must be positive");
        }
        if max_pipelines == 0 {
            anyhow::bail!("AGENT_MAX_PIPELINES must be positive");
        }
        if max_concurrent_probes == 0 {
            anyhow::bail!("AGENT_MAX_CONCURRENT_PROBES must be positive");
        }

        Ok(Self {
            bind,
            agent_id: env::var("AGENT_ID").unwrap_or_else(|_| "media-node-01".into()),
            auth_mode,
            // Отсутствующая переменная становится None; ниже это допустимо только при явном legacy-режиме.
            api_token,
            data_dir: env::var("AGENT_DATA_DIR")
                .map(PathBuf::from)
                .unwrap_or_else(|_| PathBuf::from("./data")),
            ffmpeg_bin: env::var("FFMPEG_BIN").unwrap_or_else(|_| "ffmpeg".into()),
            ffprobe_bin: env::var("FFPROBE_BIN").unwrap_or_else(|_| "ffprobe".into()),
            probe_timeout: Duration::from_secs(probe_timeout_seconds),
            ready_timeout: Duration::from_secs(ready_timeout_seconds),
            output_ready_timeout: Duration::from_secs(output_ready_timeout_seconds),
            output_probe_host,
            output_probe_username,
            output_probe_password,
            output_health_interval: Duration::from_secs(output_health_interval_seconds),
            output_stall_timeout: Duration::from_secs(output_stall_timeout_seconds),
            max_pipelines,
            max_concurrent_probes,
        })
    }
}

fn optional_env(name: &str) -> Result<Option<String>> {
    match env::var(name) {
        Ok(value) => Ok(Some(value)),
        Err(env::VarError::NotPresent) => Ok(None),
        Err(_) => anyhow::bail!("{name} must be valid UTF-8"),
    }
}

fn parse_auth_config(
    mode: Option<&str>,
    token: Option<String>,
) -> Result<(AuthMode, Option<String>)> {
    let auth_mode = match mode.unwrap_or("required") {
        "required" => AuthMode::Required,
        "legacy" => AuthMode::Legacy,
        _ => anyhow::bail!("AGENT_AUTH_MODE must be 'required' or 'legacy'"),
    };

    if token
        .as_deref()
        .is_some_and(|value| value.trim().is_empty())
    {
        anyhow::bail!("AGENT_API_TOKEN must not be empty or whitespace-only");
    }
    if auth_mode == AuthMode::Required && token.is_none() {
        anyhow::bail!("AGENT_API_TOKEN is required when AGENT_AUTH_MODE=required");
    }

    Ok((auth_mode, token))
}

#[cfg(test)]
mod tests {
    use super::{parse_auth_config, AuthMode};

    #[test]
    fn required_auth_rejects_missing_empty_and_whitespace_tokens() {
        assert!(parse_auth_config(None, None).is_err());
        assert!(parse_auth_config(Some("required"), Some(String::new())).is_err());
        assert!(parse_auth_config(Some("required"), Some(" \t\n ".into())).is_err());
    }

    #[test]
    fn required_auth_is_the_default_and_accepts_a_token() {
        assert_eq!(
            parse_auth_config(None, Some("secret-value".into())).unwrap(),
            (AuthMode::Required, Some("secret-value".into()))
        );
    }

    #[test]
    fn legacy_auth_requires_explicit_mode_and_enforces_configured_token() {
        assert_eq!(
            parse_auth_config(Some("legacy"), None).unwrap(),
            (AuthMode::Legacy, None)
        );
        assert_eq!(
            parse_auth_config(Some("legacy"), Some("secret-value".into())).unwrap(),
            (AuthMode::Legacy, Some("secret-value".into()))
        );
    }

    #[test]
    fn invalid_auth_mode_is_rejected_without_echoing_input() {
        let error =
            parse_auth_config(Some("invalid-mode"), Some("sensitive-token".into())).unwrap_err();
        assert!(!error.to_string().contains("sensitive-token"));
    }
}
