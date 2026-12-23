"""Build a portable offline report beside the verified image files."""
import sys
import json
from pathlib import Path
from analysis_run import verify


def build(folder):
    meta,rows,first=verify(folder)
    path=folder/"audit.json"
    audit=json.loads(path.read_text(encoding="utf8")) if path.exists() else None
    data=json.dumps(dict(meta=meta,rows=rows,first=first,audit=audit),ensure_ascii=False,allow_nan=False).replace("<",r"\u003c")
    template=Path(__file__).with_name("viewer.html").read_text(encoding="utf8")
    (folder/"index.html").write_text(template.replace("/*DATA*/",data),encoding="utf8")


if __name__=="__main__":
    build(Path(sys.argv[1]))
