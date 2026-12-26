"""Pinned Cosmic Ray bridge operating only on disposable workspace files."""

import json
import sys
from pathlib import Path

from cosmic_ray.config import load_config
from cosmic_ray.mutating import mutate_code
from cosmic_ray.plugins import get_distributor, get_operator
from cosmic_ray.work_db import WorkDB

mode = sys.argv[1]
if mode == "discover":
    db = WorkDB("/work/discovery.sqlite", WorkDB.Mode.open)
    source = Path(sys.argv[2]).read_text()
    rows = []
    for item in db.work_items:
        spec = item.mutations[0]
        if len(sys.argv) == 5 and (
            spec.start_pos[0] < int(sys.argv[3]) or spec.end_pos[0] > int(sys.argv[4])
        ):
            continue
        changed = mutate_code(
            source, get_operator(spec.operator_name)(**spec.operator_args), spec.occurrence
        )
        if changed is not None:
            rows.append(
                dict(
                    operator=spec.operator_name,
                    occurrence=spec.occurrence,
                    start=spec.start_pos[0],
                    end=spec.end_pos[0],
                    mutated=changed,
                )
            )
    db.close()
    Path("/work/discovered.json").write_text(json.dumps(rows))
elif mode == "prepare":
    request = json.loads(Path("/work/request.json").read_text())
    source_db = WorkDB("/work/discovery.sqlite", WorkDB.Mode.open)
    selected = {(r["operator"], r["occurrence"]) for r in request["selected"]}
    matching = [
        item
        for item in source_db.work_items
        if (item.mutations[0].operator_name, item.mutations[0].occurrence) in selected
    ]
    if len(matching) != len(selected):
        raise ValueError("Selected work items missing or ambiguous")
    db = WorkDB(request["session"], WorkDB.Mode.create)
    db.clear()
    db.add_work_items(matching)
    db.close()
    source_db.close()
elif mode == "run":
    request = json.loads(Path("/work/request.json").read_text())
    db = WorkDB(request["session"], WorkDB.Mode.open)
    matching = [
        item
        for item in db.work_items
        if item.mutations[0].operator_name == request["operator"]
        and item.mutations[0].occurrence == request["occurrence"]
    ]
    if len(matching) != 1:
        raise ValueError("Exact selected work item missing or ambiguous")
    config = load_config("/work/config.toml")
    get_distributor("local")(
        matching,
        config.test_command,
        config.timeout,
        config.distributor_config,
        on_task_complete=lambda job, result: db.set_result(job, result),
    )
    result = dict(db.results)[matching[0].job_id]
    Path("/work/result.json").write_text(
        json.dumps(
            dict(
                output=result.output or "",
                native_status=str(result.test_outcome),
                worker_outcome=str(result.worker_outcome),
                native_diff=result.diff,
            )
        )
    )
    db.close()
