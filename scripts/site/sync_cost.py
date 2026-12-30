"""Build the four signed workbooks and their formula snapshots using the local demo."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from io import BytesIO
import json
from pathlib import Path

from app import demo, masking
from app.demo import rfq, rfq_match

# The same factor is used for all masked workbooks in one build. Queries and
# user-supplied sheets use the runtime's normal session coefficient.
FACTOR = 0.86


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n", encoding="utf-8")


class Example:
    """Replay only the pre-approved demo choices, rechecking every candidate."""
    def __init__(self, ids, groups):
        self.ids = ids
        self.by_id = {group[0]["id"]: n for n, group in enumerate(groups)}
        self.request = None

    def chat_json(self, system, user, **kwargs):
        payload = json.loads(user)
        correct = {}
        for row in payload["requests"]:
            line = row["line"]
            choice = self.by_id[self.ids[line - 1]]
            if choice not in row["options"]:
                raise ValueError("路演样表候选已变化，请重新核对预设设备")
            correct[str(line)] = choice
        self.request = dict(payload, correct=correct)
        return {"items": [{"line": int(n), "choice": value} for n, value in correct.items()]}


def sync(root, dest):
    bundle = demo.current()
    samples = dest / "public/data/samples"
    samples.mkdir(parents=True, exist_ok=True)
    presets = json.loads((root / "scripts/site/presets.json").read_bytes())
    if set(presets) != set(rfq.FORMS):
        raise ValueError("样表已更新，需要重新确认预设设备")
    for n, name in enumerate(demo.INQUIRIES, 1):
        (samples / f"inquiry-{n}.xlsx").write_bytes(bundle.checked("inquiry/" + name).read_bytes())
    templates, requests = {}, {}
    with closing(bundle.connect()) as conn:
        groups = rfq_match._eligible(conn)
        for n, key in enumerate(rfq.FORMS, 1):
            raw = rfq.original(key)
            sample = f"forms-{n}"
            (samples / (sample + ".xlsx")).write_bytes(raw)
            lines = rfq.parse(BytesIO(raw))
            client = Example(presets[key], groups)
            matches, stats = rfq_match.match_forms(conn, client, lines)
            if (stats["failed"] or not client.request or
                    [m.quote_item_ids[:1] for m in matches] != [[idx] for idx in presets[key]]):
                raise ValueError(f"{sample} 样表匹配已变化，请核查")
            requests[sample] = client.request
            templates[sample] = (key, lines, matches)
    write(dest / "worker/rfq.json", requests)

    def render(sample):
        key, lines, original = templates[sample]
        matches = masking.mask_matches(original)
        with closing(bundle.connect()) as conn:
            base = rfq.fill(key, lines, matches, masked, conn=conn, preview=True)
            if not base["ready"] or base["masked"] != masked:
                raise ValueError("路演试算没有就绪")
            workbook = rfq.fill(key, lines, matches, masked, conn=conn)
        folder = samples / "masked" if masked else samples
        write(folder / (sample + ".json"), {
            "cost": base,
            "prices": [m.suggested_price for m in matches],
            "refs": [] if masked else [f"Q-{m.quote_item_ids[0]:04d}" for m in matches],
            "factor": FACTOR if masked else 1,
        })
        (folder / (sample + "-filled.xlsx")).write_bytes(workbook)
        print(f"{sample} {'masked' if masked else 'demo'}: workbook + formula snapshot", flush=True)

    enabled, factor = masking.is_enabled(), masking._coefficient
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            for masked in (False, True):
                masking.set_enabled(masked)
                masking._coefficient = FACTOR
                list(pool.map(render, templates))
    finally:
        masking.set_enabled(enabled)
        masking._coefficient = factor


if __name__ == "__main__":
    import sys
    sync(Path(__file__).resolve().parents[2], Path(sys.argv[1]))
