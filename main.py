# ================================================================
#  🏭 KIDTEUNG BAKERY — FastAPI Backend
#  เชื่อม Google Apps Script ↔ PostgreSQL
#  File: main.py
# ================================================================

from fastapi import FastAPI, HTTPException, Depends, Security, Request
from fastapi.security.api_key import APIKeyHeader
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from contextlib import asynccontextmanager
from datetime import datetime, date
from typing import Optional, List
import asyncpg
import os
from dotenv import load_dotenv
import logging

load_dotenv()

# ── Logging ──────────────────────────────────────
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)

# ── Config ──────────────────────────────────────
DB_URL   = os.getenv("DATABASE_URL")          # postgresql://user:pass@host:5432/dbname
API_KEY  = os.getenv("API_KEY", "kidteung-secret-2024")
API_KEY_NAME = "X-API-Key"

api_key_header = APIKeyHeader(name=API_KEY_NAME, auto_error=False)

# ── DB Pool ──────────────────────────────────────
pool: asyncpg.Pool = None

@asynccontextmanager
async def lifespan(app: FastAPI):
    global pool
    logger.info("🔌 Connecting to PostgreSQL...")
    pool = await asyncpg.create_pool(DB_URL, min_size=2, max_size=10)
    await init_tables()
    logger.info("✅ Database ready")
    yield
    await pool.close()
    logger.info("🔌 Database disconnected")

app = FastAPI(
    title="🏭 Kidteung Bakery API",
    description="REST API สำหรับระบบวางแผนการผลิต",
    version="1.0.0",
    lifespan=lifespan,
)

# ── CORS (ให้ Apps Script เรียกได้) ──────────────
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],   # Apps Script ไม่ส่ง Origin ปกติ
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── Auth ─────────────────────────────────────────
async def verify_key(key: str = Security(api_key_header)):
    if key != API_KEY:
        raise HTTPException(status_code=403, detail="Invalid API Key")
    return key

# ================================================================
#  INIT TABLES
# ================================================================
async def init_tables():
    async with pool.acquire() as conn:
        await conn.execute("""
        -- Users
        CREATE TABLE IF NOT EXISTS users (
            id          SERIAL PRIMARY KEY,
            email       TEXT UNIQUE NOT NULL,
            name        TEXT NOT NULL,
            role        TEXT NOT NULL,
            dept        TEXT,
            status      TEXT DEFAULT 'ใช้งาน',
            created_at  TIMESTAMPTZ DEFAULT NOW()
        );

        -- BOM
        CREATE TABLE IF NOT EXISTS bom (
            id          SERIAL PRIMARY KEY,
            prod_code   TEXT NOT NULL,
            prod_name   TEXT NOT NULL,
            dept        TEXT NOT NULL,
            prod_unit   TEXT,
            mat_code    TEXT NOT NULL,
            mat_name    TEXT NOT NULL,
            qty_per_unit NUMERIC(15,6) NOT NULL DEFAULT 0,
            mat_unit    TEXT,
            store       INT  NOT NULL DEFAULT 1,
            note        TEXT,
            updated_at  TIMESTAMPTZ DEFAULT NOW(),
            updated_by  TEXT,
            UNIQUE(prod_code, mat_code, store)
        );

        -- Production Plans
        CREATE TABLE IF NOT EXISTS production_plans (
            id          SERIAL PRIMARY KEY,
            prod_date   DATE,
            wo_number   TEXT,
            dept        TEXT,
            prod_code   TEXT,
            prod_name   TEXT,
            qty_plan    NUMERIC(12,3) DEFAULT 0,
            unit        TEXT,
            requested_by TEXT,
            note        TEXT,
            synced_at   TIMESTAMPTZ DEFAULT NOW(),
            UNIQUE(wo_number, prod_code, dept)
        );

        -- Actual Productions
        CREATE TABLE IF NOT EXISTS actual_productions (
            id          SERIAL PRIMARY KEY,
            prod_date   DATE,
            wo_number   TEXT,
            dept        TEXT,
            prod_code   TEXT,
            prod_name   TEXT,
            qty_plan    NUMERIC(12,3) DEFAULT 0,
            qty_actual  NUMERIC(12,3) DEFAULT 0,
            unit        TEXT,
            produced_by TEXT,
            note        TEXT,
            synced_at   TIMESTAMPTZ DEFAULT NOW()
        );

        -- Requisitions (ใบเบิก header)
        CREATE TABLE IF NOT EXISTS requisitions (
            id          SERIAL PRIMARY KEY,
            req_no      TEXT UNIQUE,
            wo_number   TEXT,
            prod_date   DATE,
            dept        TEXT,
            store_num   INT,
            store_label TEXT,
            req_by      TEXT,
            printed_by  TEXT,
            print_date  TIMESTAMPTZ DEFAULT NOW()
        );

        -- Requisition Items (ใบเบิก รายการวัตถุดิบ)
        CREATE TABLE IF NOT EXISTS requisition_items (
            id          SERIAL PRIMARY KEY,
            req_id      INT REFERENCES requisitions(id) ON DELETE CASCADE,
            seq         INT,
            mat_code    TEXT,
            mat_name    TEXT,
            qty_req     NUMERIC(12,3),
            unit        TEXT,
            note        TEXT
        );

        -- Sync Log (ติดตามการ sync)
        CREATE TABLE IF NOT EXISTS sync_logs (
            id          SERIAL PRIMARY KEY,
            table_name  TEXT,
            action      TEXT,
            rows_count  INT,
            synced_by   TEXT,
            synced_at   TIMESTAMPTZ DEFAULT NOW(),
            status      TEXT DEFAULT 'success',
            message     TEXT
        );

        -- Indexes
        CREATE INDEX IF NOT EXISTS idx_plan_date   ON production_plans(prod_date);
        CREATE INDEX IF NOT EXISTS idx_plan_dept   ON production_plans(dept);
        CREATE INDEX IF NOT EXISTS idx_actual_date ON actual_productions(prod_date);
        CREATE INDEX IF NOT EXISTS idx_bom_prod    ON bom(prod_code);
        CREATE INDEX IF NOT EXISTS idx_req_dept    ON requisitions(dept);
        """)
        logger.info("✅ Tables initialized")

# ================================================================
#  HELPERS
# ================================================================
def row_to_dict(record):
    if record is None:
        return None
    return dict(record)

def rows_to_list(records):
    return [dict(r) for r in records]

async def log_sync(conn, table, action, count, synced_by="apps-script", status="success", msg=""):
    await conn.execute(
        "INSERT INTO sync_logs(table_name,action,rows_count,synced_by,status,message) VALUES($1,$2,$3,$4,$5,$6)",
        table, action, count, synced_by, status, msg
    )

# ================================================================
#  ROOT
# ================================================================
@app.get("/")
async def root():
    return {
        "service"  : "Kidteung Bakery API",
        "version"  : "1.0.0",
        "status"   : "running",
        "timestamp": datetime.now().isoformat(),
    }

@app.get("/health")
async def health():
    try:
        async with pool.acquire() as conn:
            await conn.fetchval("SELECT 1")
        return {"status": "ok", "db": "connected"}
    except Exception as e:
        return JSONResponse(status_code=503, content={"status": "error", "db": str(e)})

# ================================================================
#  BOM
# ================================================================
@app.get("/bom", dependencies=[Depends(verify_key)])
async def get_bom(prod_code: Optional[str] = None, dept: Optional[str] = None, store: Optional[int] = None):
    async with pool.acquire() as conn:
        q = "SELECT * FROM bom WHERE 1=1"
        params = []
        if prod_code:
            params.append(prod_code); q += f" AND prod_code=${ len(params)}"
        if dept:
            params.append(dept);      q += f" AND dept=${len(params)}"
        if store:
            params.append(store);     q += f" AND store=${len(params)}"
        q += " ORDER BY prod_code, store, mat_code"
        rows = await conn.fetch(q, *params)
        return {"ok": True, "data": rows_to_list(rows), "count": len(rows)}

@app.post("/bom/sync", dependencies=[Depends(verify_key)])
async def sync_bom(request: Request):
    """รับ BOM ทั้งหมดจาก Apps Script แล้ว upsert"""
    body = await request.json()
    rows = body.get("rows", [])
    synced_by = body.get("synced_by", "apps-script")

    if not rows:
        return {"ok": False, "msg": "ไม่มีข้อมูล"}

    async with pool.acquire() as conn:
        async with conn.transaction():
            count = 0
            for r in rows:
                await conn.execute("""
                    INSERT INTO bom(prod_code,prod_name,dept,prod_unit,mat_code,mat_name,qty_per_unit,mat_unit,store,note,updated_at,updated_by)
                    VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,NOW(),$11)
                    ON CONFLICT(prod_code,mat_code,store) DO UPDATE SET
                        prod_name=EXCLUDED.prod_name, dept=EXCLUDED.dept,
                        prod_unit=EXCLUDED.prod_unit, mat_name=EXCLUDED.mat_name,
                        qty_per_unit=EXCLUDED.qty_per_unit, mat_unit=EXCLUDED.mat_unit,
                        note=EXCLUDED.note, updated_at=NOW(), updated_by=EXCLUDED.updated_by
                """,
                str(r[0]), str(r[1]), str(r[2]), str(r[3]),
                str(r[4]), str(r[5]), float(r[6]) if r[6] else 0,
                str(r[7]), int(r[8]) if r[8] else 1,
                str(r[9]) if len(r)>9 else "", synced_by)
                count += 1

            await log_sync(conn, "bom", "sync", count, synced_by)
            logger.info(f"✅ BOM synced {count} rows by {synced_by}")
            return {"ok": True, "synced": count}

# ================================================================
#  PRODUCTION PLAN
# ================================================================
@app.get("/plans", dependencies=[Depends(verify_key)])
async def get_plans(
    dept: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    wo: Optional[str] = None,
    limit: int = 500
):
    async with pool.acquire() as conn:
        q = "SELECT * FROM production_plans WHERE 1=1"
        params = []
        if dept:
            params.append(dept);      q += f" AND dept=${len(params)}"
        if date_from:
            params.append(date_from); q += f" AND prod_date>=${len(params)}"
        if date_to:
            params.append(date_to);   q += f" AND prod_date<=${len(params)}"
        if wo:
            params.append(wo);        q += f" AND wo_number=${len(params)}"
        params.append(limit)
        q += f" ORDER BY prod_date DESC, dept LIMIT ${len(params)}"
        rows = await conn.fetch(q, *params)
        return {"ok": True, "data": rows_to_list(rows), "count": len(rows)}

@app.post("/plans/sync", dependencies=[Depends(verify_key)])
async def sync_plans(request: Request):
    """sync แผนการผลิต (upsert by wo_number+prod_code+dept)"""
    body = await request.json()
    rows = body.get("rows", [])
    synced_by = body.get("synced_by", "apps-script")

    async with pool.acquire() as conn:
        async with conn.transaction():
            count = 0
            for r in rows:
                if not r[3]: continue   # ต้องมี prod_code
                prod_date = None
                if r[0]:
                    try: prod_date = datetime.strptime(str(r[0])[:10], "%Y-%m-%d").date()
                    except: pass
                await conn.execute("""
                    INSERT INTO production_plans(prod_date,wo_number,dept,prod_code,prod_name,qty_plan,unit,requested_by,note,synced_at)
                    VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,NOW())
                    ON CONFLICT(wo_number,prod_code,dept) DO UPDATE SET
                        prod_date=EXCLUDED.prod_date, prod_name=EXCLUDED.prod_name,
                        qty_plan=EXCLUDED.qty_plan, unit=EXCLUDED.unit,
                        requested_by=EXCLUDED.requested_by, note=EXCLUDED.note, synced_at=NOW()
                """,
                prod_date, str(r[1]), str(r[2]), str(r[3]), str(r[4]),
                float(r[5]) if r[5] else 0, str(r[6]), str(r[7]),
                str(r[8]) if len(r)>8 else "")
                count += 1

            await log_sync(conn, "production_plans", "sync", count, synced_by)
            return {"ok": True, "synced": count}

# ================================================================
#  ACTUAL PRODUCTION
# ================================================================
@app.get("/actual", dependencies=[Depends(verify_key)])
async def get_actual(
    dept: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    prod_code: Optional[str] = None,
    limit: int = 500
):
    async with pool.acquire() as conn:
        q = "SELECT * FROM actual_productions WHERE 1=1"
        params = []
        if dept:
            params.append(dept);      q += f" AND dept=${len(params)}"
        if date_from:
            params.append(date_from); q += f" AND prod_date>=${len(params)}"
        if date_to:
            params.append(date_to);   q += f" AND prod_date<=${len(params)}"
        if prod_code:
            params.append(prod_code); q += f" AND prod_code=${len(params)}"
        params.append(limit)
        q += f" ORDER BY prod_date DESC LIMIT ${len(params)}"
        rows = await conn.fetch(q, *params)
        return {"ok": True, "data": rows_to_list(rows), "count": len(rows)}

@app.post("/actual/sync", dependencies=[Depends(verify_key)])
async def sync_actual(request: Request):
    """sync บันทึกการผลิตจริง"""
    body = await request.json()
    rows = body.get("rows", [])
    synced_by = body.get("synced_by", "apps-script")

    async with pool.acquire() as conn:
        async with conn.transaction():
            count = 0
            for r in rows:
                if not r[3]: continue
                prod_date = None
                if r[0]:
                    try: prod_date = datetime.strptime(str(r[0])[:10], "%Y-%m-%d").date()
                    except: pass
                await conn.execute("""
                    INSERT INTO actual_productions(prod_date,wo_number,dept,prod_code,prod_name,qty_plan,qty_actual,unit,produced_by,note,synced_at)
                    VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,NOW())
                """,
                prod_date, str(r[1]), str(r[2]), str(r[3]), str(r[4]),
                float(r[5]) if r[5] else 0, float(r[6]) if r[6] else 0,
                str(r[7]), str(r[8]), str(r[9]) if len(r)>9 else "")
                count += 1

            await log_sync(conn, "actual_productions", "sync", count, synced_by)
            return {"ok": True, "synced": count}

# ================================================================
#  REQUISITION (ใบเบิก)
# ================================================================
@app.post("/requisitions/save", dependencies=[Depends(verify_key)])
async def save_requisition(request: Request):
    """บันทึกใบเบิกพร้อม items"""
    body = await request.json()
    meta  = body.get("meta", {})
    items = body.get("items", [])

    if not meta.get("reqNo"):
        return {"ok": False, "msg": "ไม่มีเลขที่ใบเบิก"}

    async with pool.acquire() as conn:
        async with conn.transaction():
            prod_date = None
            if meta.get("prodDate"):
                try: prod_date = datetime.strptime(str(meta["prodDate"])[:10], "%d/%m/%Y").date()
                except:
                    try: prod_date = datetime.strptime(str(meta["prodDate"])[:10], "%Y-%m-%d").date()
                    except: pass

            # Insert or update requisition header
            req_id = await conn.fetchval("""
                INSERT INTO requisitions(req_no,wo_number,prod_date,dept,store_num,store_label,req_by,printed_by,print_date)
                VALUES($1,$2,$3,$4,$5,$6,$7,$8,NOW())
                ON CONFLICT(req_no) DO UPDATE SET
                    wo_number=EXCLUDED.wo_number, prod_date=EXCLUDED.prod_date,
                    printed_by=EXCLUDED.printed_by, print_date=NOW()
                RETURNING id
            """,
            meta.get("reqNo"), meta.get("woNum",""), prod_date,
            meta.get("deptName",""), int(meta.get("storeNum",1)),
            meta.get("storeLabel",""), meta.get("reqBy",""), meta.get("printedBy",""))

            # Delete old items then insert new
            await conn.execute("DELETE FROM requisition_items WHERE req_id=$1", req_id)
            for i, item in enumerate(items):
                await conn.execute("""
                    INSERT INTO requisition_items(req_id,seq,mat_code,mat_name,qty_req,unit,note)
                    VALUES($1,$2,$3,$4,$5,$6,$7)
                """,
                req_id, i+1,
                item.get("matCode",""), item.get("matName",""),
                float(item.get("qty",0)), item.get("unit",""),
                item.get("note",""))

            await log_sync(conn, "requisitions", "save", 1, meta.get("printedBy",""))
            return {"ok": True, "req_id": req_id, "req_no": meta.get("reqNo"), "items": len(items)}

@app.get("/requisitions", dependencies=[Depends(verify_key)])
async def get_requisitions(
    dept: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    store: Optional[int] = None,
    limit: int = 200
):
    async with pool.acquire() as conn:
        q = """
            SELECT r.*, COUNT(ri.id) as item_count
            FROM requisitions r
            LEFT JOIN requisition_items ri ON ri.req_id = r.id
            WHERE 1=1
        """
        params = []
        if dept:
            params.append(dept);  q += f" AND r.dept=${len(params)}"
        if store:
            params.append(store); q += f" AND r.store_num=${len(params)}"
        if date_from:
            params.append(date_from); q += f" AND r.prod_date>=${len(params)}"
        if date_to:
            params.append(date_to);   q += f" AND r.prod_date<=${len(params)}"
        q += " GROUP BY r.id ORDER BY r.print_date DESC"
        params.append(limit); q += f" LIMIT ${len(params)}"
        rows = await conn.fetch(q, *params)
        return {"ok": True, "data": rows_to_list(rows), "count": len(rows)}

@app.get("/requisitions/{req_id}/items", dependencies=[Depends(verify_key)])
async def get_requisition_items(req_id: int):
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT * FROM requisition_items WHERE req_id=$1 ORDER BY seq", req_id
        )
        return {"ok": True, "data": rows_to_list(rows)}

# ================================================================
#  ANALYTICS (รายงานวิเคราะห์)
# ================================================================
@app.get("/analytics/production-summary", dependencies=[Depends(verify_key)])
async def production_summary(
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    dept: Optional[str] = None
):
    """สรุปการผลิต: แผน vs จริง รายสินค้า"""
    async with pool.acquire() as conn:
        q = """
            SELECT
                p.dept,
                p.prod_code,
                p.prod_name,
                p.unit,
                COALESCE(SUM(p.qty_plan), 0)   AS total_plan,
                COALESCE(SUM(a.qty_actual), 0) AS total_actual,
                CASE WHEN SUM(p.qty_plan) > 0
                     THEN ROUND(SUM(a.qty_actual)/SUM(p.qty_plan)*100, 1)
                     ELSE 0 END                AS pct_achieved,
                COUNT(DISTINCT p.prod_date)    AS days_count
            FROM production_plans p
            LEFT JOIN actual_productions a
                ON a.prod_code=p.prod_code AND a.dept=p.dept AND a.wo_number=p.wo_number
            WHERE 1=1
        """
        params = []
        if dept:
            params.append(dept);      q += f" AND p.dept=${len(params)}"
        if date_from:
            params.append(date_from); q += f" AND p.prod_date>=${len(params)}"
        if date_to:
            params.append(date_to);   q += f" AND p.prod_date<=${len(params)}"
        q += " GROUP BY p.dept, p.prod_code, p.prod_name, p.unit ORDER BY p.dept, total_plan DESC"
        rows = await conn.fetch(q, *params)
        return {"ok": True, "data": rows_to_list(rows)}

@app.get("/analytics/bom-variance", dependencies=[Depends(verify_key)])
async def bom_variance_history(
    prod_code: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to:   Optional[str] = None,
):
    """ประวัติ Variance วัตถุดิบ"""
    async with pool.acquire() as conn:
        q = """
            SELECT
                a.prod_date, a.prod_code, a.prod_name, a.dept,
                b.mat_code, b.mat_name, b.mat_unit, b.store,
                a.qty_plan, a.qty_actual,
                ROUND((b.qty_per_unit * a.qty_plan)::numeric, 3)   AS std_qty,
                ROUND((b.qty_per_unit * a.qty_actual)::numeric, 3) AS actual_qty,
                ROUND((b.qty_per_unit * (a.qty_actual - a.qty_plan))::numeric, 3) AS variance
            FROM actual_productions a
            JOIN bom b ON b.prod_code = a.prod_code
            WHERE a.qty_actual > 0
        """
        params = []
        if prod_code:
            params.append(prod_code); q += f" AND a.prod_code=${len(params)}"
        if date_from:
            params.append(date_from); q += f" AND a.prod_date>=${len(params)}"
        if date_to:
            params.append(date_to);   q += f" AND a.prod_date<=${len(params)}"
        q += " ORDER BY a.prod_date DESC, a.prod_code, b.mat_code"
        rows = await conn.fetch(q, *params)
        return {"ok": True, "data": rows_to_list(rows)}

@app.get("/analytics/material-usage", dependencies=[Depends(verify_key)])
async def material_usage(
    date_from: Optional[str] = None,
    date_to:   Optional[str] = None,
    store:     Optional[int] = None,
):
    """สรุปการใช้วัตถุดิบรวม"""
    async with pool.acquire() as conn:
        q = """
            SELECT
                b.store, b.mat_code, b.mat_name, b.mat_unit,
                ROUND(SUM(b.qty_per_unit * a.qty_actual)::numeric, 3) AS total_used,
                COUNT(DISTINCT a.prod_code) AS used_in_products
            FROM actual_productions a
            JOIN bom b ON b.prod_code = a.prod_code
            WHERE a.qty_actual > 0
        """
        params = []
        if store:
            params.append(store);     q += f" AND b.store=${len(params)}"
        if date_from:
            params.append(date_from); q += f" AND a.prod_date>=${len(params)}"
        if date_to:
            params.append(date_to);   q += f" AND a.prod_date<=${len(params)}"
        q += " GROUP BY b.store, b.mat_code, b.mat_name, b.mat_unit ORDER BY b.store, total_used DESC"
        rows = await conn.fetch(q, *params)
        return {"ok": True, "data": rows_to_list(rows)}

# ================================================================
#  SYNC LOG
# ================================================================
@app.get("/sync-logs", dependencies=[Depends(verify_key)])
async def get_sync_logs(limit: int = 50):
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT * FROM sync_logs ORDER BY synced_at DESC LIMIT $1", limit
        )
        return {"ok": True, "data": rows_to_list(rows)}
