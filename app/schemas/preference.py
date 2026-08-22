from pydantic import BaseModel, ConfigDict


class PreferenceBase(BaseModel):
    key: str
    value: str


class PreferenceCreate(PreferenceBase):
    pass


class PreferenceUpdate(BaseModel):
    value: str


class PreferenceRead(PreferenceBase):
    id: int
    user_id: int

    model_config = ConfigDict(from_attributes=True)
