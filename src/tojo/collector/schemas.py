from pydantic import AwareDatetime, BaseModel, Field, StrictInt, StrictStr, field_validator

RAILWAY = "odpt.Railway:Tobu.Tojo"
TRAIN = "Train"
INFO = "TrainInformation"


class TimedRow(BaseModel):
    valid: AwareDatetime = Field(alias="dct:valid")

    @field_validator("valid", "generated", mode="before", check_fields=False)
    @classmethod
    def require_string(cls, value):
        if not isinstance(value, str) or "T" not in value:
            raise ValueError("expected ISO datetime")
        return value


class Row(TimedRow):
    railway: str = Field(alias="odpt:railway")
    generated: AwareDatetime = Field(alias="dc:date")


class Train(Row):
    identifier: StrictStr = Field(alias="owl:sameAs", min_length=1)
    station: StrictStr = Field(alias="odpt:fromStation", min_length=1)
    destination: StrictStr | None = Field(None, alias="odpt:toStation", min_length=1)
    delay: StrictInt = Field(alias="odpt:delay", ge=0)

    number: str | None = Field(None, alias="odpt:trainNumber")
    operator: str | None = Field(None, alias="odpt:operator")
    direction: str | None = Field(None, alias="odpt:railDirection")
    terminus: str | None = Field(None, alias="odpt:destinationStation")
    timetable: str | None = Field(None, alias="odpt:trainTimetable")

    @field_validator("terminus", "timetable", mode="before")
    @classmethod
    def single_value(cls, value):
        if isinstance(value, list) and len(value) == 1:
            value = value[0]
        return value if isinstance(value, str) and value.strip() else None

    @field_validator("number", "operator", "direction", mode="before")
    @classmethod
    def optional_text(cls, value):
        return value if isinstance(value, str) and value.strip() else None

    def content(self):
        return self.identifier, self.station, self.destination or "", self.delay


class Japanese(BaseModel):
    ja: StrictStr = Field(min_length=1)


class Information(Row):
    status: Japanese | None = Field(None, alias="odpt:trainInformationStatus")
    text: Japanese = Field(alias="odpt:trainInformationText")

    def content(self):
        return self.status.ja if self.status else "", self.text.ja
