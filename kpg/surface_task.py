"""일괄 작업과 명령행에서 같은 지형 편집 지시서를 실행한다."""
from dataclasses import replace

from . import surface_model as model
from .evidence import read_record
from .field_tasks import _check


def build(source, folder, *, plan, reference=None, step=None, cancel=None):
    _check(cancel)
    grid = model.Source.open(source, cancel)
    target = model.Source.open(reference, cancel) if reference else None
    if "format" in read_record(plan):
        state = model.load(grid, plan, target)
    else:
        state = model.read_plan(plan)
    if step is not None:
        state = replace(state, step=step)
    return model.write_result(folder, grid, state, reference=target, cancel=cancel)
