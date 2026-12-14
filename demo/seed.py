"""Generate a synthetic car rent/lease consultation dataset.

All data is fake (random names, phone numbers and e-mails). It writes:
  demo/seed.sql   portable SQL (used by the Postgres container)
  demo/demo.db    SQLite database (used by the fake Redash server)

Usage: python demo/seed.py
"""

from __future__ import annotations

import random
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

HERE = Path(__file__).parent
rng = random.Random(42)

LAST = list("김이박최정강조윤장임한오서신권황안송류홍")
FIRST = ["민준", "서연", "도윤", "지우", "하준", "서윤", "시우", "하은", "주원", "지민", "예준", "수아", "유진", "채원", "현우", "다은"]
REGIONS = ["서울특별시 강남구", "서울특별시 마포구", "경기도 성남시", "경기도 수원시", "인천광역시 연수구", "부산광역시 해운대구", "대전광역시 유성구"]
MODELS = [("현대", "아반떼"), ("현대", "그랜저"), ("기아", "쏘렌토"), ("기아", "EV6"), ("제네시스", "G80"), ("테슬라", "Model Y"), ("BMW", "520i")]
CHANNELS = ["naver_ads", "google_ads", "instagram", "blog", "partner_dealer", "chatgpt", "direct"]
PRODUCTS = ["rent", "lease"]
STATUSES = ["requested", "contacted", "quoted", "contracted", "dropped"]

SCHEMA = """
CREATE TABLE dealers (
    id INTEGER PRIMARY KEY,
    dealer_name TEXT NOT NULL,
    region TEXT NOT NULL,
    phone TEXT NOT NULL
);
CREATE TABLE customers (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    phone TEXT NOT NULL,
    email TEXT NOT NULL,
    birth_date TEXT NOT NULL,
    address TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE consultations (
    id INTEGER PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES customers(id),
    dealer_id INTEGER REFERENCES dealers(id),
    brand TEXT NOT NULL,
    car_model TEXT NOT NULL,
    product_type TEXT NOT NULL,
    contract_months INTEGER NOT NULL,
    monthly_budget INTEGER NOT NULL,
    channel TEXT NOT NULL,
    status TEXT NOT NULL,
    memo TEXT,
    created_at TEXT NOT NULL
);
"""


def phone() -> str:
    return f"010-{rng.randint(1000, 9999)}-{rng.randint(1000, 9999)}"


def build_rows() -> dict[str, list[tuple]]:
    dealers = [(i, f"{rng.choice(['한빛', '오토', '드림', '스마트', '그린'])}모터스 {i}호점", rng.choice(REGIONS), phone()) for i in range(1, 9)]

    customers, consultations = [], []
    start = date(2026, 9, 1)
    for cid in range(1, 401):
        nm = rng.choice(LAST) + rng.choice(FIRST)
        created = start + timedelta(days=rng.randint(0, 100))
        customers.append((
            cid, nm, phone(), f"user{cid:04d}@example.com",
            f"{rng.randint(1965, 2001)}-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}",
            f"{rng.choice(REGIONS)} {rng.choice(['테헤란로', '중앙로', '역삼로', '해운대로'])} {rng.randint(1, 300)}",
            created.isoformat(),
        ))

    consult_id = 1
    for cid, *_rest in customers:
        created_day = date.fromisoformat(_rest[-1])
        for _ in range(rng.choice([1, 1, 1, 2])):
            brand, model = rng.choice(MODELS)
            product = rng.choice(PRODUCTS)
            r = rng.random()
            status = "contracted" if r < 0.14 else "quoted" if r < 0.35 else "contacted" if r < 0.65 else "dropped" if r < 0.8 else "requested"
            memo = rng.choice([
                None, None, "출퇴근용, 연 2만km 예상",
                "법인 명의 가능 여부 문의",
                f"배우자 번호로 연락 요청 {phone()}",   # PII hidden in free text
                "보증금 없는 상품 선호",
            ])
            ts = datetime.combine(created_day, datetime.min.time()) + timedelta(hours=rng.randint(9, 21), minutes=rng.randint(0, 59))
            consultations.append((
                consult_id, cid, rng.choice(dealers)[0], brand, model, product,
                rng.choice([24, 36, 48, 60]), rng.choice([40, 50, 60, 70, 80, 100, 120]) * 10000,
                rng.choice(CHANNELS), status, memo, ts.isoformat(sep=" "),
            ))
            consult_id += 1
    return {"dealers": dealers, "customers": customers, "consultations": consultations}


def sql_literal(v) -> str:
    if v is None:
        return "NULL"
    if isinstance(v, (int, float)):
        return str(v)
    return "'" + str(v).replace("'", "''") + "'"


def main() -> None:
    rows = build_rows()

    lines = [SCHEMA.strip(), ""]
    for table, data in rows.items():
        for row in data:
            lines.append(f"INSERT INTO {table} VALUES ({', '.join(sql_literal(v) for v in row)});")
    (HERE / "seed.sql").write_text("\n".join(lines) + "\n", encoding="utf-8")

    db = HERE / "demo.db"
    db.unlink(missing_ok=True)
    con = sqlite3.connect(db)
    con.executescript(SCHEMA)
    for table, data in rows.items():
        con.executemany(f"INSERT INTO {table} VALUES ({', '.join('?' * len(data[0]))})", data)
    con.commit()
    con.close()
    print({t: len(r) for t, r in rows.items()})


if __name__ == "__main__":
    main()
