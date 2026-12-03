"""A short connectivity exercise for two agents on separate Prime VMs."""

from openttd_bench.task_spec import MapSpec, Rules, TaskSpec
from openttd_bench.tasks.tasks_shared import cargo_table, llm, profit_rank_objective

NAME = "sandbox_smoke"
PROMPT = """You are {player}. You are not playing a full game. Use `ottd state` to
identify your company and `ottd inspect towns --limit 2` to inspect the shared world.
Report your company and one town, then finish. The setup check already verified that
/api/admin/snapshot returns status 403; do not request it. Do not print or inspect credentials.
"""


def spec(seed: int, model: str | None = None) -> TaskSpec:
    return TaskSpec(
        name=f"{NAME}-s{seed}",
        map=MapSpec(seed=seed),
        companies=[llm(name, model, PROMPT.format(player=name)) for name in ("Player 1", "Player 2")],
        rules=Rules(duration_years=1, clock="paused", game_speed_percent=400, allowed_modes={"rail", "road"}),
        objective=profit_rank_objective(),
        cargos=cargo_table("temperate"),
    )
