from pydantic import SecretStr
from pydantic_settings import BaseSettings


class LiveSettings(BaseSettings):
    odpt_challenge_api_key: SecretStr
