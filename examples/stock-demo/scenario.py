"""执行一次库存扣减、重复提交、约束失败和恢复，使用独立内存数据库。"""

import json
from pathlib import Path
import sqlite3
import sys
import time


def run():
    """校验真实事务回滚和重试后的库存。"""
    db = sqlite3.connect(":memory:")
    db.executescript(Path("schema.sql").read_text())
    with db:
        db.execute("INSERT INTO stock VALUES (1, 10)")
        db.execute("INSERT INTO orders VALUES (101)")
        db.execute("UPDATE stock SET quantity=quantity-1 WHERE id=1")
    fault = time.monotonic_ns()
    try:
        db.execute("UPDATE stock SET quantity=quantity-1 WHERE id=1")
        db.execute("INSERT INTO orders VALUES (101)")
    except sqlite3.IntegrityError:
        detected = time.monotonic_ns()
        db.rollback()
    else:
        raise RuntimeError("重复订单没有触发唯一性约束")
    quantity = db.execute("SELECT quantity FROM stock WHERE id=1").fetchone()[0]
    with db:
        db.execute("INSERT INTO orders VALUES (102)")
        db.execute("UPDATE stock SET quantity=quantity-1 WHERE id=1")
    record = db.execute("SELECT id,quantity FROM stock WHERE id=1").fetchone()
    count = db.execute("SELECT count(*) FROM orders").fetchone()[0]
    recovered = time.monotonic_ns()
    db.close()
    sample = json.loads(Path("response.json").read_text())
    return dict(
        checks=dict(
            rollback=quantity == 9,
            unique_orders=count == 2,
            response={"id": record[0], "quantity": record[1]} == sample,
        ),
        recovery=dict(
            duplicate=dict(
                fault_ms=0,
                detected_ms=(detected - fault) / 1e6,
                recovered_ms=(recovered - fault) / 1e6,
            )
        ),
    )


if __name__ == "__main__":
    data = run()
    if len(sys.argv) > 1:
        Path(sys.argv[1]).write_text(json.dumps(data), encoding="utf-8")
    sys.exit(0 if all(data["checks"].values()) else 1)
