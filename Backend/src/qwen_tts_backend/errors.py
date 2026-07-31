class BackendError(Exception):
    code = "backend_error"
    retryable = False

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or "The TTS backend could not complete the request.")


class ModelUnavailableError(BackendError):
    code = "model_unavailable"
    retryable = True


class QueueBackpressureError(BackendError):
    code = "backpressure"
    retryable = True


class StaleInferenceError(BackendError):
    code = "stale_inference"
    retryable = False


class VoiceNotFoundError(BackendError):
    code = "voice_not_found"
    retryable = False
