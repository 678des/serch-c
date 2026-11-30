"""
記事の自動選別 → LINE通知(複数ユーザー対応・Gemini版)

pip install google-genai supabase requests python-dotenv

.env(このファイルと同じフォルダ):
  SUPABASE_URL=...
  SUPABASE_SERVICE_ROLE_KEY=...   (service_role キー。サーバー側だけで使う)
  GEMINI_API_KEY=...
  LINE_TOKEN=...                  (LINE Messaging API のチャネルアクセストークン)
  DRY_RUN=1                       (1 なら LINE に送らず print だけ。本番は消すか 0)

流れ: ユーザーごとに「未採点の記事」を取る → AIが採点 → しきい値超えをLINEに通知
"""
import os
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
from dotenv import load_dotenv
from google import genai
from google.genai import types
from supabase import create_client

load_dotenv(dotenv_path=Path(__file__).resolve().parent / ".env")

sb = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])
ai = genai.Client(api_key=os.environ["GEMINI_API_KEY"])

MODEL = "gemini-3.5-flash-lite"
BATCH = 20        # 1回のAPI呼び出しで採点する記事数
DAYS = 3          # 何日前までの記事を対象にするか
THRESHOLD = 7     # このスコア以上を通知
DRY_RUN = os.environ.get("DRY_RUN", "0") == "1"
JST = timezone(timedelta(hours=9))


# ---------- コンテキスト ----------
def build_context(user):
    """profile の列から、AIに渡す状況説明を作る"""
    fields = [
        ("将来の目標", user.get("career_goal")),
        ("興味のあること", user.get("interests")),
        ("今やっていること", user.get("current_actions")),
        ("悩み", user.get("worries")),
    ]
    return "\n".join(f"【{label}】{v.strip()}" for label, v in fields if v and v.strip())


# ---------- AI ----------
def scoring_system(context):
    return f"""あなたは記事の選別係です。ユーザーの状況:
{context}

各記事を次のJSON配列だけで返してください(前置き・コードブロック不要)。
[{{"id": 数値, "score": 0-10, "reason": "40字以内"}}]

採点の基準:

- 特別な才能や実績のない人が、普通の進路を歩んだ実例ほど高得点
- 学生・未経験の立場から書かれた記事は加点
- 就職先・年収・つまずいた点まで書かれた実例は加点
- 就活のポートフォリオに関する内容は加点
- 1週間以内に、お金をかけず、一人で始められる行動が書かれた記事ほど高得点

- 一般論や評論、将来予測だけの記事は低得点
- 不安を煽る記事、根拠のない励ましだけの記事は低得点
- 年収1000万や起業などの派手な成功談は、参考になりにくいので低得点
- 有料記事の場合は0点


- reasonには「この人の経歴は、ユーザーの状況とどこが近いか」や、「読んだ後に最初にできることは何か」を書く


"""


def judge(articles, context):
    """articles を採点して [{id, score, reason}] を返す。失敗時は例外"""
    payload = [
        {"id": a["id"], "title": a["title"], "summary": a["summary"] or ""}
        for a in articles
    ]
    res = ai.models.generate_content(
        model=MODEL,
        contents=json.dumps(payload, ensure_ascii=False),
        config=types.GenerateContentConfig(
            system_instruction=scoring_system(context),
            max_output_tokens=8000,  # 思考トークンで途中切れしないよう多めに
            response_mime_type="application/json",
        ),
    )
    text = res.text or ""
    start, end = text.find("["), text.rfind("]")
    if start == -1 or end == -1:
        raise ValueError("JSON配列が見つからない")
    return json.loads(text[start:end + 1])


# ---------- LINE ----------
def push_line(line_user_id, text):
    """成功したら True。失敗したら False(通知済みにしない)"""
    try:
        r = requests.post(
            "https://api.line.me/v2/bot/message/push",
            headers={"Authorization": f"Bearer {os.environ['LINE_TOKEN']}"},
            json={"to": line_user_id, "messages": [{"type": "text", "text": text[:4900]}]},
            timeout=10,
        )
        r.raise_for_status()
        return True
    except Exception as e:
        print("LINE送信失敗:", e)
        return False


# ---------- ユーザーごとの処理 ----------
def count_sent_today(user_id):
    start = datetime.now(JST).replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
    res = (
        sb.table("user_article_scores")
        .select("article_id", count="exact")
        .eq("user_id", user_id)
        .eq("notified", True)
        .gte("notified_at", start)
        .execute()
    )
    return res.count or 0


def run_for_user(user):
    context = build_context(user)
    if not context:
        print(f"user {user['id']}: コンテキスト未設定のためスキップ")
        return

    rows = sb.rpc(
        "unjudged_for_user", {"p_user": user["id"], "p_days": DAYS, "p_limit": 100}
    ).execute().data
    if not rows:
        print(f"user {user['id']}: 未採点の記事なし")
        return

    by_id = {r["id"]: r for r in rows}
    candidates = []  # 通知候補

    for i in range(0, len(rows), BATCH):
        chunk = rows[i:i + BATCH]
        try:
            results = judge(chunk, context)
        except Exception as e:
            print("採点失敗:", e)
            continue  # 保存しない → 次回やり直し

        saved = []
        for r in results:
            a = by_id.get(r.get("id"))
            if not a:
                continue
            try:
                score = max(0, min(10, int(r["score"])))
            except (KeyError, ValueError, TypeError):
                continue
            reason = str(r.get("reason", ""))[:100]
            saved.append({
                "user_id": user["id"], "article_id": a["id"],
                "score": score, "reason": reason,
            })
            if score >= THRESHOLD:
                candidates.append({**a, "score": score, "reason": reason})

        # 低スコアでも保存する = 判定済みの印(AIが返さなかった記事は次回また拾われる)
        if saved:
            sb.table("user_article_scores").upsert(saved).execute()
        print(f"user {user['id']}: {len(saved)}/{len(chunk)}件を採点")

    # 通知: 高得点順に、1日の上限まで
    line_user_id = user.get("line_user_id")
    if not line_user_id and not DRY_RUN:
        print(f"user {user['id']}: line_user_id 未設定のため通知なし")
        return

    sent = count_sent_today(user["id"])
    limit = user.get("daily_limit") or 5
    candidates.sort(key=lambda c: c["score"], reverse=True)

    for c in candidates:
        if sent >= limit:
            break
        # URLはAIが出したものではなく、DBの値を使う
        text = f"【{c['score']}点】{c['title']}\n{c['reason']}\n{c['url']}"

        if DRY_RUN:
            print("-" * 60)
            print(text)
            continue  # 送らない・通知済みにもしない

        if push_line(line_user_id, text):
            sb.table("user_article_scores").update({
                "notified": True,
                "notified_at": datetime.now(timezone.utc).isoformat(),
            }).eq("user_id", user["id"]).eq("article_id", c["id"]).execute()
            sent += 1


def main():
    users = (
        sb.table("profile")
        .select("id,career_goal,interests,current_actions,worries,line_user_id,daily_limit")
        .execute()
        .data
    )
    for user in users:
        try:
            run_for_user(user)
        except Exception as e:
            print(f"user {user['id']} 失敗:", e)  # 1人の失敗で全体を止めない


if __name__ == "__main__":
    main()