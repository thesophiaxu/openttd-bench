"""Pinned industry-set profiles. Economy cargo tables are measured in OpenTTD 15.3."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

from openttd_bench.task_spec import CargoRow, NewGRF

Economy = Literal["temperate_basic", "arctic_basic", "tropic_basic", "steeltown", "in_a_hot_country"]


class FIRSConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: Literal["5.2.0"] = "5.2.0"
    economy: Economy = "temperate_basic"

    def profile(self) -> dict:
        return json.loads((Path(__file__).parent / "data" / f"firs-{self.version}.json").read_text())[self.economy]

    def cargos(self) -> list[CargoRow]:
        return [CargoRow.model_validate(row) for row in self.profile()["cargos"]]

    def newgrfs(self) -> list[NewGRF]:
        # The small compatibility set retains stock vehicles but enables refitting to
        # industry-set cargos. Without it many FIRS cargos cannot be hauled at all.
        return [NewGRF(
            name="FIRS Industries 5.2.0", content_id=10247755,
            grfid="f1250009", md5="6bb8b38e04ece5224bbceca86a4b5e9c",
            url="https://bananas-cdn.openttd.org/newgrf/f1250009/6bb8b38e04ece5224bbceca86a4b5e9c/firs-5.2.0.tar.gz",
            filename="firs-5.2.0.tar.gz",
            sha256="7688edf7b57f383df5346aec4e67389659f27f9d34ac3aa2ff696bd534025479",
            grf_path="FIRS_Industries_5-5.2.0/firs.grf",
            grf_sha256="862dcdfbbd1ca1499b23a2c1eed47b43639eb2c163024a088552dffa6b49dad6",
            parameters=[self.profile()["parameter"]],
        ), NewGRF(
            name="ECS & FIRS vehicle set 2014.11.26", content_id=107988,
            grfid="4a530117", md5="ca32127c974fd70434f9ca4e0ad4a501",
            url="https://bananas-cdn.openttd.org/newgrf/4a530117/ca32127c974fd70434f9ca4e0ad4a501/ecs-firs-vehicles.tar.gz",
            filename="ecs-firs-vehicles.tar.gz",
            sha256="54275c726398550c3c095b201390d026794656971dc4ec9d2413e757190f697a",
            grf_path="ECS__FIRS_vehicle_set-2014.11.26/EFrefit.grf",
            grf_sha256="018e648d4d26c99e62d9589f4b420f30a44f317a592501159851a53080e0a510",
        )]
