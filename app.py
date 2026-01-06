# -*- coding: utf-8 -*-
import os
import csv
import sqlite3
import time
import random
from functools import wraps
from datetime import datetime, timezone, timedelta
from flask import (
    Flask, g, request, jsonify, render_template, redirect, url_for,
    session, send_file, Response, flash
)

APP_TITLE = "点菜系统 · Web Final"
DB_PATH = os.environ.get("DATABASE_PATH", os.path.join(os.path.dirname(__file__), "ordering.db"))


# 后台口令：可用环境变量覆盖（更安全）
# Windows PowerShell:  $env:ADMIN_PASS="123456"
# macOS/Linux:         export ADMIN_PASS="123456"
ADMIN_PASS = os.environ.get("ADMIN_PASS", "admin123")
SECRET_KEY = os.environ.get("SECRET_KEY", "change-me-please")  # 可自行改

app = Flask(__name__)

@app.template_filter("fmt_dt")
def fmt_dt(value):
    if not value:
        return ""

    try:
        dt = datetime.fromisoformat(value)
    except Exception:
        return str(value)

    # 如果没有时区信息，一律当作 UTC
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)

    # 手动转成北京时间（UTC + 8）
    bj_tz = timezone(timedelta(hours=8))
    dt = dt.astimezone(bj_tz)

    return dt.strftime("%Y-%m-%d %H:%M:%S")


app.secret_key = SECRET_KEY


# -----------------------------
# Utils
# -----------------------------
from datetime import datetime, timezone

def now_str():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")



def make_order_no():
    t = time.strftime("%Y%m%d-%H%M%S")
    r = random.randint(100, 999)
    return f"{t}-{r}"


def money(x: float) -> str:
    return f"¥{x:.2f}"


def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(exc):
    conn = g.pop("db", None)
    if conn:
        conn.close()


def init_db():
    conn = db()
    conn.execute("""
    CREATE TABLE IF NOT EXISTS dishes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        category TEXT NOT NULL,
        price REAL NOT NULL,
        description TEXT DEFAULT '',
        is_active INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL
    )
    """)

    conn.execute("""
    CREATE TABLE IF NOT EXISTS orders (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        order_no TEXT NOT NULL UNIQUE,
        table_no TEXT NOT NULL,
        note TEXT DEFAULT '',
        status TEXT NOT NULL DEFAULT 'NEW',  -- NEW / COOKING / DONE / CANCELED
        total REAL NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL
    )
    """)

    conn.execute("""
    CREATE TABLE IF NOT EXISTS order_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        order_id INTEGER NOT NULL,
        dish_id INTEGER,
        dish_name TEXT NOT NULL,
        unit_price REAL NOT NULL,
        qty INTEGER NOT NULL,
        line_sum REAL NOT NULL,
        FOREIGN KEY(order_id) REFERENCES orders(id)
    )
    """)

    # 预置菜品（仅当数据库为空时）
    cur = conn.execute("SELECT COUNT(*) AS c FROM dishes")
    if cur.fetchone()["c"] == 0:
        seed = [
            ("招牌红烧肉", "热菜", 38.0, "肥而不腻，入口即化", 1),
            ("宫保鸡丁", "热菜", 28.0, "酸甜微辣，花生香脆", 1),
            ("鱼香茄子", "热菜", 22.0, "经典下饭，酱香浓郁", 1),
            ("番茄炒蛋", "热菜", 16.0, "家常必点，酸甜适口", 1),
            ("清炒时蔬", "热菜", 14.0, "清爽健康，脆嫩新鲜", 1),
            ("麻辣牛肉面", "主食", 18.0, "汤浓味足，微麻微辣", 1),
            ("扬州炒饭", "主食", 16.0, "粒粒分明，配料丰富", 1),
            ("小笼包(6只)", "主食", 15.0, "皮薄馅多，汤汁饱满", 1),
            ("红油抄手", "主食", 17.0, "红油香辣，口感爽滑", 1),
            ("紫菜蛋花汤", "汤品", 8.0, "清淡鲜美", 1),
            ("酸辣汤", "汤品", 10.0, "酸辣开胃", 1),
            ("玉米排骨汤", "汤品", 12.0, "温润香甜", 1),
            ("可乐", "饮品", 6.0, "冰爽畅快", 1),
            ("柠檬茶", "饮品", 9.0, "清香解腻", 1),
            ("矿泉水", "饮品", 3.0, "简单纯净", 1),
        ]
        conn.executemany(
            "INSERT INTO dishes(name, category, price, description, is_active, created_at) VALUES(?,?,?,?,?,?)",
            [(a, b, c, d, e, now_str()) for (a, b, c, d, e) in seed]
        )
    conn.commit()


@app.before_request
def _ensure_db():
    init_db()


def admin_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("is_admin"):
            return redirect(url_for("admin_login", next=request.path))
        return fn(*args, **kwargs)
    return wrapper


@app.get("/favicon.ico")
def favicon():
    return Response(status=204)


# -----------------------------
# Customer pages
# -----------------------------
@app.get("/")
def index():
    # 分类列表
    conn = db()
    cats = [r["category"] for r in conn.execute(
        "SELECT DISTINCT category FROM dishes WHERE is_active=1 ORDER BY category"
    ).fetchall()]
    return render_template("index.html", title=APP_TITLE, categories=cats)


@app.get("/my")
def my_orders():
    # 用浏览器 cookie 记一个“顾客标识”（非常轻量，免登录演示版）
    customer_key = session.get("customer_key")
    if not customer_key:
        # 第一次进入给一个标识
        session["customer_key"] = make_order_no()
        customer_key = session["customer_key"]

    # 我们用 table_no + customer_key 组合太复杂；演示版：把 customer_key 记录在 note 前缀
    # 实际做法应加 customer_id/openid。这里不加提问，直接实现“可用”。
    conn = db()
    orders = conn.execute("""
        SELECT * FROM orders
        WHERE note LIKE ?
        ORDER BY id DESC
        LIMIT 50
    """, (f"[CK:{customer_key}]%",)).fetchall()

    return render_template("my_orders.html", title="我的订单", orders=orders, money=money)


@app.get("/receipt/<order_no>")
def receipt(order_no: str):
    conn = db()
    o = conn.execute("SELECT * FROM orders WHERE order_no=?", (order_no,)).fetchone()
    if not o:
        return "订单不存在", 404
    items = conn.execute("SELECT * FROM order_items WHERE order_id=? ORDER BY id", (o["id"],)).fetchall()
    return render_template("receipt.html", title=f"小票 {order_no}", order=o, items=items, money=money)


# -----------------------------
# APIs (Customer)
# -----------------------------
@app.get("/api/dishes")
def api_dishes():
    conn = db()
    category = (request.args.get("category") or "").strip()
    q = (request.args.get("q") or "").strip().lower()

    sql = "SELECT * FROM dishes WHERE is_active=1"
    params = []
    if category:
        sql += " AND category=?"
        params.append(category)
    if q:
        sql += " AND (lower(name) LIKE ? OR lower(description) LIKE ?)"
        params.extend([f"%{q}%", f"%{q}%"])
    sql += " ORDER BY category, id"

    rows = conn.execute(sql, params).fetchall()
    return jsonify([dict(r) for r in rows])


@app.post("/api/order")
def api_create_order():
    payload = request.get_json(force=True)
    table_no = str(payload.get("table_no", "")).strip()
    note = str(payload.get("note", "")).strip()
    items_in = payload.get("items", [])

    if not table_no:
        return jsonify({"ok": False, "error": "请填写桌号/取餐号"}), 400
    if not items_in:
        return jsonify({"ok": False, "error": "购物车为空"}), 400

    # 顾客标识（免登录可“查我的订单”）
    customer_key = session.get("customer_key")
    if not customer_key:
        session["customer_key"] = make_order_no()
        customer_key = session["customer_key"]
    note_full = f"[CK:{customer_key}] " + (note if note else "")

    conn = db()
    order_no = make_order_no()
    created_at = now_str()

    # 计算总价 & 写明细
    total = 0.0
    final_items = []
    for it in items_in:
        dish_id = int(it.get("dish_id", 0))
        qty = int(it.get("qty", 0))
        if qty <= 0:
            continue
        d = conn.execute("SELECT * FROM dishes WHERE id=? AND is_active=1", (dish_id,)).fetchone()
        if not d:
            continue
        unit_price = float(d["price"])
        line_sum = unit_price * qty
        total += line_sum
        final_items.append({
            "dish_id": dish_id,
            "dish_name": d["name"],
            "unit_price": unit_price,
            "qty": qty,
            "line_sum": line_sum
        })

    if not final_items:
        return jsonify({"ok": False, "error": "菜品无效或已下架"}), 400

    # 写订单
    conn.execute("""
        INSERT INTO orders(order_no, table_no, note, status, total, created_at)
        VALUES(?,?,?,?,?,?)
    """, (order_no, table_no, note_full, "NEW", total, created_at))
    order_id = conn.execute("SELECT id FROM orders WHERE order_no=?", (order_no,)).fetchone()["id"]

    conn.executemany("""
        INSERT INTO order_items(order_id, dish_id, dish_name, unit_price, qty, line_sum)
        VALUES(?,?,?,?,?,?)
    """, [(order_id, x["dish_id"], x["dish_name"], x["unit_price"], x["qty"], x["line_sum"]) for x in final_items])

    conn.commit()

    return jsonify({
        "ok": True,
        "order_no": order_no,
        "total": total,
        "receipt_url": url_for("receipt", order_no=order_no)
    })


@app.get("/api/my_orders")
def api_my_orders():
    customer_key = session.get("customer_key")
    if not customer_key:
        return jsonify([])
    conn = db()
    rows = conn.execute("""
        SELECT * FROM orders
        WHERE note LIKE ?
        ORDER BY id DESC
        LIMIT 50
    """, (f"[CK:{customer_key}]%",)).fetchall()
    return jsonify([dict(r) for r in rows])


# -----------------------------
# Admin login
# -----------------------------
@app.get("/admin/login")
def admin_login():
    return render_template("admin_login.html", title="后台登录")


@app.post("/admin/login")
def admin_login_post():
    pw = request.form.get("password", "")
    if pw == ADMIN_PASS:
        session["is_admin"] = True
        return redirect(url_for("admin_orders"))
    flash("口令错误", "error")
    return redirect(url_for("admin_login"))


@app.get("/admin/logout")
def admin_logout():
    session.clear()
    return redirect(url_for("index"))


# -----------------------------
# Admin pages
# -----------------------------
@app.get("/admin")
@admin_required
def admin_orders():
    conn = db()
    status = (request.args.get("status") or "").strip()
    q = (request.args.get("q") or "").strip()

    sql = "SELECT * FROM orders WHERE 1=1"
    params = []
    if status:
        sql += " AND status=?"
        params.append(status)
    if q:
        # 支持按桌号/订单号搜索
        sql += " AND (order_no LIKE ? OR table_no LIKE ?)"
        params.extend([f"%{q}%", f"%{q}%"])
    sql += " ORDER BY id DESC LIMIT 200"

    orders = conn.execute(sql, params).fetchall()
    return render_template("admin_orders.html", title="后台 · 订单", orders=orders, money=money, status=status, q=q)


@app.post("/admin/order/<order_no>/status")
@admin_required
def admin_update_status(order_no: str):
    new_status = request.form.get("status", "NEW").strip()
    if new_status not in ("NEW", "COOKING", "DONE", "CANCELED"):
        new_status = "NEW"
    conn = db()
    conn.execute("UPDATE orders SET status=? WHERE order_no=?", (new_status, order_no))
    conn.commit()
    return redirect(url_for("admin_orders", status=request.args.get("status", ""), q=request.args.get("q", "")))


@app.get("/admin/order/<order_no>")
@admin_required
def admin_order_detail(order_no: str):
    conn = db()
    o = conn.execute("SELECT * FROM orders WHERE order_no=?", (order_no,)).fetchone()
    if not o:
        return "订单不存在", 404
    items = conn.execute("SELECT * FROM order_items WHERE order_id=? ORDER BY id", (o["id"],)).fetchall()
    return render_template("receipt.html", title=f"后台小票 {order_no}", order=o, items=items, money=money, admin=True)


@app.get("/admin/dishes")
@admin_required
def admin_dishes():
    conn = db()
    rows = conn.execute("SELECT * FROM dishes ORDER BY is_active DESC, category, id").fetchall()
    return render_template("admin_dishes.html", title="后台 · 菜品管理", dishes=rows)


@app.post("/admin/dishes/add")
@admin_required
def admin_add_dish():
    name = (request.form.get("name") or "").strip()
    category = (request.form.get("category") or "").strip()
    price = request.form.get("price") or "0"
    desc = (request.form.get("description") or "").strip()
    is_active = 1 if request.form.get("is_active") == "1" else 0

    try:
        price = float(price)
    except Exception:
        price = 0.0

    if not name or not category or price <= 0:
        flash("新增失败：名称/分类/价格需有效", "error")
        return redirect(url_for("admin_dishes"))

    conn = db()
    conn.execute("""
        INSERT INTO dishes(name, category, price, description, is_active, created_at)
        VALUES(?,?,?,?,?,?)
    """, (name, category, price, desc, is_active, now_str()))
    conn.commit()
    flash("新增菜品成功", "ok")
    return redirect(url_for("admin_dishes"))


@app.post("/admin/dishes/<int:dish_id>/update")
@admin_required
def admin_update_dish(dish_id: int):
    name = (request.form.get("name") or "").strip()
    category = (request.form.get("category") or "").strip()
    price = request.form.get("price") or "0"
    desc = (request.form.get("description") or "").strip()
    is_active = 1 if request.form.get("is_active") == "1" else 0

    try:
        price = float(price)
    except Exception:
        price = 0.0

    if not name or not category or price <= 0:
        flash("更新失败：名称/分类/价格需有效", "error")
        return redirect(url_for("admin_dishes"))

    conn = db()
    conn.execute("""
        UPDATE dishes
        SET name=?, category=?, price=?, description=?, is_active=?
        WHERE id=?
    """, (name, category, price, desc, is_active, dish_id))
    conn.commit()
    flash("更新成功", "ok")
    return redirect(url_for("admin_dishes"))


@app.post("/admin/dishes/<int:dish_id>/delete")
@admin_required
def admin_delete_dish(dish_id: int):
    conn = db()
    conn.execute("DELETE FROM dishes WHERE id=?", (dish_id,))
    conn.commit()
    flash("删除成功", "ok")
    return redirect(url_for("admin_dishes"))


@app.get("/admin/export/orders.csv")
@admin_required
def admin_export_orders_csv():
    conn = db()
    rows = conn.execute("""
        SELECT order_no, table_no, status, total, created_at, note
        FROM orders
        ORDER BY id DESC
        LIMIT 2000
    """).fetchall()

    path = os.path.join(os.path.dirname(__file__), "orders_export.csv")
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["order_no", "table_no", "status", "total", "created_at", "note"])
        for r in rows:
            w.writerow([r["order_no"], r["table_no"], r["status"], r["total"], r["created_at"], r["note"]])

    return send_file(path, as_attachment=True, download_name="orders_export.csv")


@app.get("/admin/clear")
@admin_required
def admin_clear():
    # 清空订单（保留菜品）
    conn = db()
    conn.execute("DELETE FROM order_items")
    conn.execute("DELETE FROM orders")
    conn.commit()
    return redirect(url_for("admin_orders"))


# -----------------------------
# Run
# -----------------------------
if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    app.run(host="0.0.0.0", port=port, debug=False)

