import re


def classify(body):
    labels = set()
    for sentence in re.split(r"[。！？\n]", body):
        if re.search("見込|おそれ|恐れ|可能性|場合が|予報|予定|計画運休", sentence):
            labels.add("予告")
        elif re.search("遅れはありません|遅延はありません|平常どおり|平常通り|平常運転", sentence):
            labels.add("平常運転")
        else:
            if re.search("運転を?再開しました", sentence):
                labels.add("運転再開の案内")
            if re.search("運転を?見合わせています|運転見合わせ中", sentence):
                labels.add("運転見合わせの案内")
            if re.search(
                "(遅れ|遅延)(が生じています|が出ています|ています|が発生しています|がでています|中)",
                sentence,
            ):
                labels.add("遅延の案内")
    return " / ".join(sorted(labels)) or "判定保留"
