from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "IP资产中心"
    database_url: str = "sqlite:///./ipam.db"
    auth_username: str = "admin"
    auth_password: str = "admin123"
    auth_secret: str = "ipam-simple-secret"
    auth_token_days: int = 7
    scan_fallback_ports: str = "443,80,22,3389"
    max_scan_hosts: int = 512

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def fallback_ports(self) -> tuple[int, ...]:
        ports: list[int] = []
        for value in self.scan_fallback_ports.split(","):
            value = value.strip()
            if value.isdigit():
                ports.append(int(value))
        return tuple(ports) or (443, 80, 22, 3389)


settings = Settings()
