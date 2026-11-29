//! HTTP-слой агента на Axum.
//!
//! Handler-функции здесь намеренно тонкие: извлекают данные запроса,
//! проверяют Bearer token и передают выполнение `PipelineManager`.

use std::sync::Arc;

use axum::{
    extract::{Extension, Path, Request, State},
    http::{header, HeaderMap, StatusCode},
    middleware::{self, Next},
    response::{IntoResponse, Response},
    routing::{get, post},
    Json, Router,
};
use serde::Serialize;
use tower_http::services::ServeDir;
use uuid::Uuid;

use crate::{
    config::{AuthMode, Config},
    ffmpeg,
    manager::{ManagerError, PipelineManager},
    metrics::Metrics,
    model::StartPipelineRequest,
};

/// Состояние приложения, доступное каждому HTTP handler.
///
/// `Arc<AppState>` — потокобезопасный reference counter. Каждый параллельный
/// запрос получает дешёвую ссылку на общий объект, а не отдельный manager.
#[derive(Clone)]
pub struct AppState {
    pub config: Config,
    pub manager: PipelineManager,
    pub metrics: Metrics,
}

/// Собирает таблицу маршрутов приложения.
pub fn router(state: AppState) -> Router {
    let hls_dir = state.config.data_dir.join("hls");
    let protected = Router::new()
        .route("/v1/pipelines", post(start).get(list))
        .route("/v1/pipelines/{camera_id}", get(get_one).delete(stop))
        .route("/metrics", get(metrics))
        // ServeDir раздаёт созданные FFmpeg файлы m3u8 и ts как HTTP-статику.
        .nest_service("/hls", ServeDir::new(hls_dir))
        .route_layer(middleware::from_fn(authenticate));
    Router::new()
        // GET /health и /ready специально доступны без токена: их опрашивают
        // Docker/Kubernetes health checks. Метрики Prometheus вынесены под auth middleware.
        .route("/health", get(health))
        .route("/ready", get(ready))
        .merge(protected)
        .layer(Extension(state.config.clone()))
        // with_state перемещает AppState внутрь Router. После этого локальная
        // переменная state больше недоступна: владение передано Router.
        .with_state(Arc::new(state))
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct HealthResponse {
    status: &'static str,
}

async fn health() -> Json<HealthResponse> {
    Json(HealthResponse { status: "UP" })
}

async fn ready(State(state): State<Arc<AppState>>) -> Result<Json<HealthResponse>, ApiError> {
    ffmpeg::verify_binary(&state.config.ffmpeg_bin)
        .await
        .map_err(|_| ApiError::unavailable("media tools unavailable"))?;
    ffmpeg::verify_binary(&state.config.ffprobe_bin)
        .await
        .map_err(|_| ApiError::unavailable("media tools unavailable"))?;
    Ok(Json(HealthResponse { status: "READY" }))
}

async fn metrics(State(state): State<Arc<AppState>>) -> Response {
    match state.metrics.encode() {
        Ok(body) => (
            StatusCode::OK,
            [(header::CONTENT_TYPE, "text/plain; version=0.0.4")],
            body,
        )
            .into_response(),
        Err(error) => ApiError::internal(error.to_string()).into_response(),
    }
}

async fn start(
    // State и Json — extractors Axum. Framework сам извлекает их
    // соответственно из состояния приложения, заголовков и тела запроса.
    State(state): State<Arc<AppState>>,
    Json(request): Json<StartPipelineRequest>,
) -> Result<impl IntoResponse, ApiError> {
    // `?` здесь использует реализацию From<ManagerError> for ApiError ниже.
    let status = state.manager.start(request).await?;
    Ok((StatusCode::ACCEPTED, Json(status)))
}

async fn list(State(state): State<Arc<AppState>>) -> Result<impl IntoResponse, ApiError> {
    Ok(Json(state.manager.list().await))
}

async fn get_one(
    State(state): State<Arc<AppState>>,
    Path(camera_id): Path<Uuid>,
) -> Result<impl IntoResponse, ApiError> {
    Ok(Json(state.manager.get(camera_id).await?))
}

async fn stop(
    State(state): State<Arc<AppState>>,
    Path(camera_id): Path<Uuid>,
) -> Result<impl IntoResponse, ApiError> {
    Ok(Json(state.manager.stop(camera_id).await?))
}

async fn authenticate(
    Extension(config): Extension<Config>,
    request: Request,
    next: Next,
) -> Response {
    if authorize(&config, request.headers()).is_ok() {
        next.run(request).await
    } else {
        ApiError::new(StatusCode::UNAUTHORIZED, "unauthorized").into_response()
    }
}

fn authorize(config: &Config, headers: &HeaderMap) -> Result<(), ApiError> {
    // Отсутствие токена разрешено только после явного выбора legacy-режима в конфигурации.
    let expected = match (&config.auth_mode, &config.api_token) {
        (AuthMode::Legacy, None) => return Ok(()),
        (_, Some(expected)) => expected,
        (_, None) => return Err(ApiError::new(StatusCode::UNAUTHORIZED, "unauthorized")),
    };
    // Цепочка Option не вызывает исключений: неверный UTF-8, отсутствующий
    // заголовок или неправильный prefix в итоге дадут None.
    let supplied = headers
        .get(header::AUTHORIZATION)
        .and_then(|value| value.to_str().ok())
        .and_then(|value| value.strip_prefix("Bearer "));
    if supplied.is_some_and(|value| constant_time_eq(expected.as_bytes(), value.as_bytes())) {
        Ok(())
    } else {
        Err(ApiError::new(StatusCode::UNAUTHORIZED, "unauthorized"))
    }
}

fn constant_time_eq(expected: &[u8], supplied: &[u8]) -> bool {
    let mut difference = expected.len() ^ supplied.len();
    for index in 0..expected.len().max(supplied.len()) {
        let left = expected.get(index).copied().unwrap_or_default();
        let right = supplied.get(index).copied().unwrap_or_default();
        difference |= usize::from(left ^ right);
    }
    difference == 0
}

struct ApiError {
    status: StatusCode,
    message: String,
}

impl ApiError {
    fn new(status: StatusCode, message: impl Into<String>) -> Self {
        Self {
            status,
            message: message.into(),
        }
    }

    fn internal(message: impl Into<String>) -> Self {
        Self::new(StatusCode::INTERNAL_SERVER_ERROR, message)
    }

    fn unavailable(message: impl Into<String>) -> Self {
        Self::new(StatusCode::SERVICE_UNAVAILABLE, message)
    }
}

impl From<ManagerError> for ApiError {
    /// Преобразует ошибки прикладного слоя в семантически подходящие HTTP-коды.
    fn from(error: ManagerError) -> Self {
        let status = match error {
            ManagerError::AlreadyExists(_) => StatusCode::CONFLICT,
            ManagerError::NotFound(_) => StatusCode::NOT_FOUND,
            ManagerError::CapacityExceeded(_) => StatusCode::TOO_MANY_REQUESTS,
            ManagerError::Invalid(_) => StatusCode::BAD_REQUEST,
        };
        Self::new(status, error.to_string())
    }
}

#[derive(Serialize)]
struct ErrorBody {
    error: String,
}

impl IntoResponse for ApiError {
    /// Trait IntoResponse сообщает Axum, как превратить ошибку в HTTP response.
    fn into_response(self) -> Response {
        (
            self.status,
            Json(ErrorBody {
                error: self.message,
            }),
        )
            .into_response()
    }
}

#[cfg(test)]
mod tests {
    use std::{path::PathBuf, time::Duration};

    use axum::{
        body::Body,
        http::{Request, StatusCode},
    };
    use tower::ServiceExt;

    use crate::{
        config::{AuthMode, Config},
        manager::PipelineManager,
        metrics::Metrics,
    };

    use super::{router, AppState};

    fn app(auth_mode: AuthMode, api_token: Option<&str>) -> axum::Router {
        let config = Config {
            bind: "127.0.0.1:0".parse().unwrap(),
            agent_id: "test-agent".into(),
            auth_mode,
            api_token: api_token.map(str::to_owned),
            data_dir: PathBuf::from("/tmp/video-ingest-agent-auth-test"),
            ffmpeg_bin: "missing-test-ffmpeg".into(),
            ffprobe_bin: "missing-test-ffprobe".into(),
            probe_timeout: Duration::from_millis(10),
            ready_timeout: Duration::from_millis(10),
            output_ready_timeout: Duration::from_millis(10),
            output_probe_host: None,
            output_probe_username: None,
            output_probe_password: None,
            output_health_interval: Duration::from_secs(1),
            output_stall_timeout: Duration::from_secs(1),
            max_pipelines: 1,
            max_concurrent_probes: 1,
        };
        let metrics = Metrics::new().unwrap();
        let manager = PipelineManager::new(config.clone(), metrics.clone());
        router(AppState {
            config,
            manager,
            metrics,
        })
    }

    async fn request(
        app: axum::Router,
        method: &str,
        uri: &str,
        token: Option<&str>,
    ) -> StatusCode {
        send(app, method, uri, token).await.status()
    }

    async fn send(
        app: axum::Router,
        method: &str,
        uri: &str,
        token: Option<&str>,
    ) -> axum::response::Response {
        let mut builder = Request::builder().method(method).uri(uri);
        if let Some(token) = token {
            builder = builder.header("authorization", format!("Bearer {token}"));
        }
        app.oneshot(builder.body(Body::empty()).unwrap())
            .await
            .unwrap()
    }

    #[tokio::test]
    async fn required_mode_rejects_missing_and_incorrect_credentials_before_pipeline_actions() {
        let app = app(AuthMode::Required, Some("configured-secret"));
        assert_eq!(
            request(app.clone(), "GET", "/v1/pipelines", None).await,
            StatusCode::UNAUTHORIZED
        );
        let denied = send(app.clone(), "GET", "/v1/pipelines", Some("wrong-secret")).await;
        assert_eq!(denied.status(), StatusCode::UNAUTHORIZED);
        let body = axum::body::to_bytes(denied.into_body(), 1024)
            .await
            .unwrap();
        let body = String::from_utf8(body.to_vec()).unwrap();
        assert_eq!(body, r#"{"error":"unauthorized"}"#);
        assert!(!body.contains("configured-secret"));
        assert_eq!(
            request(app.clone(), "POST", "/v1/pipelines", None).await,
            StatusCode::UNAUTHORIZED
        );
        assert_eq!(
            request(
                app.clone(),
                "DELETE",
                "/v1/pipelines/00000000-0000-0000-0000-000000000001",
                None
            )
            .await,
            StatusCode::UNAUTHORIZED
        );
        assert_eq!(
            request(
                app.clone(),
                "GET",
                "/v1/pipelines/00000000-0000-0000-0000-000000000001",
                None
            )
            .await,
            StatusCode::UNAUTHORIZED
        );
        assert_eq!(
            request(app.clone(), "GET", "/hls/camera/index.m3u8", None).await,
            StatusCode::UNAUTHORIZED
        );
        let response = send(
            app.clone(),
            "GET",
            "/v1/pipelines",
            Some("configured-secret"),
        )
        .await;
        assert_eq!(response.status(), StatusCode::OK);
        let body = axum::body::to_bytes(response.into_body(), 1024)
            .await
            .unwrap();
        assert_eq!(body.as_ref(), b"[]");
        assert_eq!(
            request(app, "GET", "/metrics", None).await,
            StatusCode::UNAUTHORIZED
        );
    }

    #[tokio::test]
    async fn legacy_mode_is_open_only_without_a_configured_token() {
        assert_eq!(
            request(app(AuthMode::Legacy, None), "GET", "/v1/pipelines", None).await,
            StatusCode::OK
        );
        let app = app(AuthMode::Legacy, Some("configured-secret"));
        assert_eq!(
            request(app.clone(), "GET", "/v1/pipelines", None).await,
            StatusCode::UNAUTHORIZED
        );
        assert_eq!(
            request(app, "GET", "/v1/pipelines", Some("configured-secret")).await,
            StatusCode::OK
        );
    }

    #[tokio::test]
    async fn required_mode_does_not_allow_missing_token_even_if_config_is_constructed_directly() {
        assert_eq!(
            request(app(AuthMode::Required, None), "GET", "/v1/pipelines", None).await,
            StatusCode::UNAUTHORIZED
        );
    }

    #[tokio::test]
    async fn health_is_public_and_contains_only_status() {
        let response = app(AuthMode::Required, Some("configured-secret"))
            .oneshot(
                Request::builder()
                    .uri("/health")
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(response.status(), StatusCode::OK);
        let body = axum::body::to_bytes(response.into_body(), 1024)
            .await
            .unwrap();
        let body = String::from_utf8(body.to_vec()).unwrap();
        assert_eq!(body, r#"{"status":"UP"}"#);
        assert!(!body.contains("configured-secret"));
    }
}
