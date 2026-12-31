"""用快照中的完整品名独立核对设备问法，不从被测查询结果反推范围。"""
from app import fds, timer


DEVICE_NAMES = {**fds.NAMES, "Timer": timer.names(timer.device("Timer"))}


def matches_topic(row):
    """仅用于直接问设备的场景。明确指定品类时应保留配件等全部明细。"""
    names = DEVICE_NAMES.get(row["category"])
    if names is None:
        return True
    name = (row["product_name"] or "").lower().replace(" ", "").replace("　", "")
    return name in names
