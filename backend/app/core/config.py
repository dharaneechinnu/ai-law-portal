from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://postgres:password@localhost:5432/ai_law"
    app_env: str = "development"  # anything else ("production", "staging") refuses to start with a weak SECRET_KEY
    secret_key: str = "dev-only-change-me"  # signs session JWTs; must be set to a long random value outside development
    # Fernet key that encrypts provider credentials stored in the DB. Optional: when unset, a key derived from
    # SECRET_KEY is used (the old behaviour). Setting it means rotating SECRET_KEY no longer breaks stored keys.
    encryption_key: str | None = None
    cors_origins: str = "http://localhost:5173"
    storage_dir: str = "./storage"
    embedding_dim: int = 768
    access_token_minutes: int = 60 * 8
    session_cookie_name: str = "session"
    session_cookie_secure: bool = False  # set true when served over HTTPS
    scheduler_enabled: bool = True
    login_max_failures: int = 5  # failed sign-ins per email + client address before a pause
    login_window_minutes: int = 15  # how long failures are counted, and how long the pause lasts
    public_url: str | None = None  # base URL of the web app, used in emailed links (defaults to the first CORS origin)


settings = Settings()
