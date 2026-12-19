from tojo.notice import classify

from .schemas import TRAIN


def describe(endpoint, observation, now):
    rows = [row for row in observation.rows if row.valid > now]
    excluded = observation.total - len(rows)
    if not rows:
        return f"判定不能（有効0件、対象外{excluded}件）"
    if endpoint == TRAIN:
        delays = [r.delay for r in rows if r.delay > 0]
        return f"有効{len(rows)}本、遅延{len(delays)}本、最大{max(delays, default=0)}秒、対象外{excluded}本"
    return "公式発表 " + " / ".join(
        f"{r.status.ja}（{r.text.ja}）" if r.status else r.text.ja for r in rows
    )


def _baseline_label(status, body):
    """Keep the pre-trial announcement categories for paired comparisons."""
    if "運転を再開しました" in body or "運転再開しました" in body:
        return "運転再開の案内"
    if "運転を見合わせています" in body or "運転見合わせ" in body:
        return "運転見合わせの案内"
    if "遅れ" in body or "遅延" in body:
        return "遅延の案内"
    if "平常どおり" in body or "平常通り" in body:
        return "平常運転"
    return status or "案内あり"


def service_record(endpoint, sample, *, baseline=False):
    """Retain only counts and an announcement category plus a comparison digest."""
    import hashlib
    import json

    rows = sample.rows
    base = (
        len(rows),
        sample.total - len(rows),
        max((r.generated for r in rows), default=None),
        min((r.valid for r in rows), default=None),
    )
    if not rows:
        return (*base, None, None, None, None)
    if endpoint == TRAIN:
        delays = [r.delay for r in rows]
        return (*base, sum(d > 0 for d in delays), max(delays), None, None)
    content = sorted(r.content() for r in rows)
    labels = {
        _baseline_label(status, body) if baseline else classify(body) for status, body in content
    }
    digest = hashlib.sha256(json.dumps(content).encode()).hexdigest()
    return (*base, None, None, " / ".join(sorted(labels)), digest)
