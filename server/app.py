"""
AI経営ダッシュボード デモアプリ
今野会計事務所 x カイタクイチバ 共同提案用

機能:
  1. オンボーディング（企業名・業種・月商を入力→パーソナライズ）
  2. AI役員会議シミュレーション（6名発言→CEO統合→タスク自動生成）
  3. KPIダッシュボード（業種別サンプルデータ）
  4. 経営判断ボード（案件→やる/やめる→タスク生成）
  5. 問い合わせCTA
"""

import sqlite3
import json
import os
from datetime import datetime, timedelta
from flask import Flask, request, jsonify, session
from flask_cors import CORS
import anthropic

CLIENT_DIR = os.path.join(os.path.dirname(__file__), "..", "client")
app = Flask(__name__, static_folder=os.path.abspath(CLIENT_DIR), static_url_path="")
app.secret_key = os.environ.get("SECRET_KEY", "kaitaku-demo-2026")
CORS(app)

DB_PATH = os.environ.get("DB_PATH", os.path.join(os.path.dirname(__file__), "demo.db"))


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_db()
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS demo_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            company_name TEXT NOT NULL,
            industry TEXT NOT NULL,
            monthly_sales INTEGER DEFAULT 10000000,
            employees INTEGER DEFAULT 10,
            meeting_count INTEGER DEFAULT 0,
            created_at TEXT DEFAULT (datetime('now', 'localtime'))
        );
        CREATE TABLE IF NOT EXISTS meetings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER,
            agenda TEXT NOT NULL,
            status TEXT DEFAULT 'in_progress',
            current_round INTEGER DEFAULT 1,
            ceo_summary TEXT,
            created_at TEXT DEFAULT (datetime('now', 'localtime'))
        );
        CREATE TABLE IF NOT EXISTS meeting_opinions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            meeting_id INTEGER NOT NULL,
            round INTEGER DEFAULT 1,
            role TEXT NOT NULL,
            role_name TEXT,
            emoji TEXT,
            opinion TEXT,
            created_at TEXT DEFAULT (datetime('now', 'localtime'))
        );
        CREATE TABLE IF NOT EXISTS items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER,
            title TEXT NOT NULL,
            description TEXT,
            importance TEXT DEFAULT '中',
            status TEXT DEFAULT 'pending',
            decision TEXT,
            decision_comment TEXT,
            decided_at TEXT,
            created_at TEXT DEFAULT (datetime('now', 'localtime'))
        );
        CREATE TABLE IF NOT EXISTS tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            item_id INTEGER,
            title TEXT NOT NULL,
            assignee TEXT,
            due TEXT,
            done INTEGER DEFAULT 0,
            created_at TEXT DEFAULT (datetime('now', 'localtime'))
        );
    """)
    conn.commit()
    conn.close()


@app.route("/")
def index():
    return app.send_static_file("index.html")


# ─── 業種別サンプルデータ ─────────────────────────────────────
INDUSTRY_DATA = {
    "飲食店": {
        "monthly_sales": [8500000, 7800000, 8200000, 8800000, 9200000, 9500000, 10200000, 9800000, 9000000, 8700000, 8300000, 9500000],
        "gross_rate": 65, "sga_rate": 55, "issues": [
            {"title": "原価高騰への対応", "desc": "食材原価が前年比15%上昇。メニュー価格改定かポーション調整かの判断が必要", "importance": "高"},
            {"title": "週末の人手不足", "desc": "金土日のピーク時にホール人員が1名足りない。採用か既存シフト調整か", "importance": "高"},
            {"title": "デリバリー売上の拡大", "desc": "Uber Eats経由の売上が月50万円。自社配達に切替えるか拡大するか", "importance": "中"},
        ]
    },
    "小売業": {
        "monthly_sales": [15000000, 13500000, 14200000, 15800000, 16500000, 14800000, 13200000, 14500000, 16200000, 17500000, 18200000, 19500000],
        "gross_rate": 28, "sga_rate": 22, "issues": [
            {"title": "EC売上比率の向上", "desc": "現在EC比率3%。目標10%に引き上げるための施策と投資判断", "importance": "高"},
            {"title": "在庫回転率の改善", "desc": "季節商品の売れ残りが月80万円。発注精度の向上が課題", "importance": "高"},
            {"title": "会員制度のリニューアル", "desc": "会員数は伸びているが来店頻度が低下。リピート率向上の施策", "importance": "中"},
        ]
    },
    "製造業": {
        "monthly_sales": [25000000, 23000000, 27000000, 28000000, 26000000, 24000000, 22000000, 21000000, 25000000, 29000000, 30000000, 28000000],
        "gross_rate": 35, "sga_rate": 25, "issues": [
            {"title": "受注単価の下落対策", "desc": "主要取引先からの値下げ要請。原価低減か付加価値提案か", "importance": "高"},
            {"title": "設備投資の判断", "desc": "老朽化した加工機の更新。リースか購入か、時期はいつか", "importance": "高"},
            {"title": "新規取引先の開拓", "desc": "売上の60%が1社に依存。リスク分散のための営業戦略", "importance": "中"},
        ]
    },
    "サービス業": {
        "monthly_sales": [12000000, 11000000, 11500000, 12500000, 13000000, 13500000, 12000000, 11500000, 12800000, 13200000, 12500000, 14000000],
        "gross_rate": 55, "sga_rate": 45, "issues": [
            {"title": "人材採用と定着率", "desc": "離職率が年30%。採用コスト月40万円。働き方改革と給与水準の見直し", "importance": "高"},
            {"title": "サービス品質の標準化", "desc": "担当者によってサービス品質にばらつき。マニュアル整備とOJT体制の構築", "importance": "高"},
            {"title": "DX推進", "desc": "紙の帳票と手作業が多い。業務効率化ツールの導入検討", "importance": "中"},
        ]
    },
    "IT・Web": {
        "monthly_sales": [8000000, 7500000, 9000000, 10000000, 9500000, 8500000, 7000000, 8000000, 9500000, 11000000, 10500000, 9000000],
        "gross_rate": 60, "sga_rate": 50, "issues": [
            {"title": "エンジニア採用", "desc": "案件増加に対しエンジニアが不足。外注比率が50%を超えている", "importance": "高"},
            {"title": "SaaS転換の判断", "desc": "受託中心のビジネスモデルからSaaS型への転換を検討。投資額と回収期間", "importance": "高"},
            {"title": "顧客単価の向上", "desc": "月額顧問先の単価が低い。バリューベースドプライシングの導入", "importance": "中"},
        ]
    },
}

# ─── AI役員定義（汎用版） ──────────────────────────────────────
EXECUTIVES = {
    "CFO": {"name": "CFO（最高財務責任者）", "emoji": "💹",
        "prompt": "あなたは中小企業のCFO。数字に厳格。必ず財務的根拠を示す。売上・粗利・営業利益の視点から発言。予測にはシナリオ（楽観/標準/悲観）を添える。"},
    "CTO": {"name": "CTO（最高技術責任者）", "emoji": "⚙️",
        "prompt": "あなたは中小企業のCTO。技術ドリブン・実装思考。「どうすればできるか」を考える。DX・自動化・システム化の具体的な実装案と工数見積もりを出す。"},
    "CMO": {"name": "CMO（最高マーケティング責任者）", "emoji": "📣",
        "prompt": "あなたは中小企業のCMO。データと感性の両立。「ターゲット×チャネル×メッセージ」をセットで提案。SNS・Web・紹介など実行可能な施策を具体的に。"},
    "COO": {"name": "COO（最高オペレーション責任者）", "emoji": "🏭",
        "prompt": "あなたは中小企業のCOO。現場主義。スタッフがすぐ使えるマニュアル・手順書を出す。人員配置・シフト・業務フローの最適化を提案。"},
    "CDO": {"name": "CDO（最高デザイン責任者）", "emoji": "🎨",
        "prompt": "あなたは中小企業のCDO。美意識が高くイノベーター。常識を疑う視点から発言。ブランド・UI/UX・顧客体験の改善を提案。"},
    "ExternalDirector": {"name": "外部取締役", "emoji": "🔍",
        "prompt": "あなたは外部取締役。懐疑的・保守的。必ず懸念点・リスク・未検討事項を指摘。「それは本当に大丈夫か？」を問い続ける。法的リスク・契約リスク・財務リスクを洗い出す。"},
}


# ─── オンボーディング ──────────────────────────────────────────
@app.route("/api/demo/setup", methods=["POST"])
def demo_setup():
    data = request.json
    company = data.get("company_name", "テスト株式会社")
    industry = data.get("industry", "小売業")
    monthly = data.get("monthly_sales", 10000000)
    employees = data.get("employees", 10)

    conn = get_db()
    cur = conn.execute(
        "INSERT INTO demo_sessions (company_name, industry, monthly_sales, employees) VALUES (?,?,?,?)",
        (company, industry, monthly, employees)
    )
    session_id = cur.lastrowid

    # 業種別サンプル案件を投入
    ind = INDUSTRY_DATA.get(industry, INDUSTRY_DATA["小売業"])
    for issue in ind["issues"]:
        conn.execute(
            "INSERT INTO items (session_id, title, description, importance) VALUES (?,?,?,?)",
            (session_id, issue["title"], issue["desc"], issue["importance"])
        )
    conn.commit()
    conn.close()

    return jsonify({"ok": True, "session_id": session_id, "company_name": company, "industry": industry})


@app.route("/api/demo/kpi/<int:session_id>")
def demo_kpi(session_id):
    conn = get_db()
    sess = conn.execute("SELECT * FROM demo_sessions WHERE id=?", (session_id,)).fetchone()
    conn.close()
    if not sess:
        return jsonify({"error": "session not found"}), 404

    industry = sess["industry"]
    ind = INDUSTRY_DATA.get(industry, INDUSTRY_DATA["小売業"])
    scale = sess["monthly_sales"] / ind["monthly_sales"][0]

    months = []
    for i, base_sales in enumerate(ind["monthly_sales"]):
        sales = int(base_sales * scale)
        gross = int(sales * ind["gross_rate"] / 100)
        sga = int(sales * ind["sga_rate"] / 100)
        op = gross - sga
        m = 8 + i if 8 + i <= 12 else 8 + i - 12
        ym = f"2025-{m:02d}" if m >= 8 else f"2026-{m:02d}"
        months.append({
            "year_month": ym, "sales": sales, "gross_profit": gross,
            "gross_rate": ind["gross_rate"], "sga": sga,
            "operating_profit": op, "ordinary_profit": int(op * 0.9)
        })

    total_sales = sum(m["sales"] for m in months)
    total_gp = sum(m["gross_profit"] for m in months)
    total_op = sum(m["operating_profit"] for m in months)
    n = len(months)

    return jsonify({
        "company_name": sess["company_name"],
        "industry": industry,
        "employees": sess["employees"],
        "monthly": months,
        "summary": {
            "months": n, "avg_monthly_sales": total_sales // n,
            "total_sales": total_sales, "total_gross_profit": total_gp,
            "avg_gross_rate": round(total_gp / total_sales * 100, 1) if total_sales else 0,
            "total_operating_profit": total_op,
        }
    })


# ─── 役員会議 ─────────────────────────────────────────────────
@app.route("/api/meetings", methods=["POST"])
def create_meeting():
    data = request.json
    session_id = data.get("session_id", 1)
    conn = get_db()
    # デモ制限: 1セッション5回まで
    count = conn.execute("SELECT COUNT(*) FROM meetings WHERE session_id=?", (session_id,)).fetchone()[0]
    if count >= 5:
        conn.close()
        return jsonify({"ok": False, "error": "デモ版は1セッション5回までです。導入をご検討ください。"}), 429

    cur = conn.execute("INSERT INTO meetings (session_id, agenda) VALUES (?,?)", (session_id, data["agenda"]))
    meeting_id = cur.lastrowid
    conn.execute("UPDATE demo_sessions SET meeting_count=meeting_count+1 WHERE id=?", (session_id,))
    conn.commit()
    conn.close()
    return jsonify({"ok": True, "meeting_id": meeting_id})


def _get_company_context(session_id):
    conn = get_db()
    sess = conn.execute("SELECT * FROM demo_sessions WHERE id=?", (session_id,)).fetchone()
    conn.close()
    if not sess:
        return "中小企業（詳細不明）"
    ind = INDUSTRY_DATA.get(sess["industry"], {})
    return f"""{sess['company_name']}
業種: {sess['industry']} / 従業員: {sess['employees']}名
月商: 約{sess['monthly_sales'] // 10000}万円 / 粗利率: 約{ind.get('gross_rate', 25)}%
"""


@app.route("/api/meetings/<int:meeting_id>/speak/<role>", methods=["POST"])
def exec_speak(meeting_id, role):
    try:
        if role not in EXECUTIVES:
            return jsonify({"error": "unknown role"}), 400

        exec_info = EXECUTIVES[role]
        conn = get_db()
        meeting = conn.execute("SELECT * FROM meetings WHERE id=?", (meeting_id,)).fetchone()
        if not meeting:
            conn.close()
            return jsonify({"error": "meeting not found"}), 404

        session_id = meeting["session_id"] or 1
        context = _get_company_context(session_id)

        current_opinions = conn.execute(
            "SELECT role_name, opinion FROM meeting_opinions WHERE meeting_id=? AND round=1",
            (meeting_id,)
        ).fetchall()
        conn.close()

        prior = ""
        if current_opinions:
            prior = "\n\n【先行発言】\n" + "\n".join([f"[{o['role_name']}] {o['opinion']}" for o in current_opinions])

        client = anthropic.Anthropic()
        msg = client.messages.create(
            model="claude-sonnet-4-6",
            max_tokens=600,
            system=f"{exec_info['prompt']}\n\n【企業情報】\n{context}",
            messages=[{"role": "user", "content":
                f"役員会議の議題: 「{meeting['agenda']}」{prior}\n\nあなたの専門領域から、具体的なデータ・事例・リスクを挙げて意見を述べてください。200〜400字。"}]
        )
        opinion = msg.content[0].text

        conn = get_db()
        conn.execute(
            "INSERT INTO meeting_opinions (meeting_id, round, role, role_name, emoji, opinion) VALUES (?,1,?,?,?,?)",
            (meeting_id, role, exec_info["name"], exec_info["emoji"], opinion)
        )
        conn.commit()
        conn.close()
        return jsonify({"ok": True, "role": role, "opinion": opinion, "emoji": exec_info["emoji"], "name": exec_info["name"]})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/meetings/<int:meeting_id>/ceo-summary", methods=["POST"])
def ceo_summary(meeting_id):
    try:
        conn = get_db()
        meeting = conn.execute("SELECT * FROM meetings WHERE id=?", (meeting_id,)).fetchone()
        opinions = conn.execute(
            "SELECT * FROM meeting_opinions WHERE meeting_id=? ORDER BY id", (meeting_id,)
        ).fetchall()
        session_id = meeting["session_id"] or 1
        context = _get_company_context(session_id)
        conn.close()

        discussion = "\n".join([f"[{o['role_name']}] {o['opinion']}" for o in opinions])

        client = anthropic.Anthropic()
        msg = client.messages.create(
            model="claude-sonnet-4-6",
            max_tokens=1000,
            system=f"あなたはCEO。各役員の意見を統合し、社長への最終上申をまとめる。\n\n{context}",
            messages=[{"role": "user", "content":
                f"議題: 「{meeting['agenda']}」\n\n議論:\n{discussion}\n\n「結論」「推奨アクション（優先順位付き・担当者・期限）」「注意事項」の構成で上申をまとめてください。"}]
        )
        summary = msg.content[0].text

        conn = get_db()
        conn.execute("UPDATE meetings SET ceo_summary=?, status='completed' WHERE id=?", (summary, meeting_id))
        conn.commit()
        conn.close()
        return jsonify({"ok": True, "ceo_summary": summary})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/meetings/<int:meeting_id>")
def get_meeting(meeting_id):
    conn = get_db()
    meeting = conn.execute("SELECT * FROM meetings WHERE id=?", (meeting_id,)).fetchone()
    opinions = conn.execute(
        "SELECT * FROM meeting_opinions WHERE meeting_id=? ORDER BY id", (meeting_id,)
    ).fetchall()
    conn.close()
    if not meeting:
        return jsonify({"error": "not found"}), 404
    return jsonify({"meeting": dict(meeting), "opinions": [dict(o) for o in opinions]})


# ─── 経営判断ボード ────────────────────────────────────────────
@app.route("/api/items")
def get_items():
    session_id = request.args.get("session_id", 1, type=int)
    conn = get_db()
    rows = conn.execute(
        "SELECT * FROM items WHERE session_id=? ORDER BY CASE importance WHEN '高' THEN 1 WHEN '中' THEN 2 ELSE 3 END",
        (session_id,)
    ).fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])


@app.route("/api/items/<int:item_id>/decide", methods=["POST"])
def decide_item(item_id):
    data = request.json
    decision = data.get("decision", "")
    comment = data.get("comment", "")

    conn = get_db()
    conn.execute(
        "UPDATE items SET status='decided', decision=?, decision_comment=?, decided_at=? WHERE id=?",
        (decision, comment, datetime.now().strftime("%Y-%m-%d %H:%M"), item_id)
    )
    conn.commit()

    tasks = []
    if decision in ("こうする", "やる") and comment:
        item = conn.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
        try:
            client = anthropic.Anthropic()
            msg = client.messages.create(
                model="claude-sonnet-4-6",
                max_tokens=500,
                messages=[{"role": "user", "content":
                    f"以下の経営判断をタスクに分解してください。3〜5個。JSON配列のみ返してください。\n\n案件: {item['title']}\n指示: {comment}\n\n[{{\"title\":\"タスク内容\",\"assignee\":\"担当者\",\"due\":\"YYYY-MM-DD\"}}]"}]
            )
            text = msg.content[0].text.strip()
            if "```" in text:
                text = text.split("```")[1]
                if text.startswith("json"):
                    text = text[4:]
            generated = json.loads(text)
            for t in generated:
                conn.execute(
                    "INSERT INTO tasks (item_id, title, assignee, due) VALUES (?,?,?,?)",
                    (item_id, t.get("title", ""), t.get("assignee", ""), t.get("due", ""))
                )
            conn.commit()
            tasks = [dict(r) for r in conn.execute("SELECT * FROM tasks WHERE item_id=?", (item_id,)).fetchall()]
        except Exception as e:
            print(f"タスク生成エラー: {e}")

    conn.close()
    return jsonify({"ok": True, "tasks": tasks})


@app.route("/api/items/<int:item_id>/tasks")
def get_tasks(item_id):
    conn = get_db()
    rows = conn.execute("SELECT * FROM tasks WHERE item_id=? ORDER BY id", (item_id,)).fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])


# ─── 問い合わせ ────────────────────────────────────────────────
@app.route("/api/inquiry", methods=["POST"])
def inquiry():
    data = request.json
    print(f"[問い合わせ] {data.get('company','')} / {data.get('name','')} / {data.get('email','')} / {data.get('phone','')}")
    return jsonify({"ok": True, "message": "お問い合わせありがとうございます。今野会計事務所経由でご連絡いたします。"})


init_db()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5050))
    print(f"デモアプリ起動: http://localhost:{port}")
    app.run(host="0.0.0.0", port=port, debug=True)
