# crud.py
from typing import List, Dict, Set, Any
from database import supabase_anon,supabase_admin
from fastapi import Header, HTTPException
from datetime import datetime, timezone


from dataclasses import dataclass
from fastapi import Depends, HTTPException, Header
from supabase import Client
from database import supabase_anon, create_user_supabase_client

    
def get_all_urls() -> Set[str]:
    """
    Supabaseの `articles` テーブルに保存されている全記事のURLを取得する。
    重複記事の判定用に使用。
    """
    try:
        response = supabase_anon.table("articles").select("url").execute()
        urls = {row["url"] for row in response.data}
        return urls
    except Exception as e:
        print(f"URL取得時にエラーが発生しました: {e}")
        return set()


def save_articles(articles: List[Dict[str, Any]]) -> None:
    """
    記事リスト（dictのリスト）をSupabaseの `articles` テーブルに一括保存する。
    URLの重複防止はDB側のUNIQUE制約（on_conflict="url"）と ignore_duplicates=True で制御。
    """
    if not articles:
        print("保存対象の記事がありません。")
        return

    try:
        supabase_admin.table("articles").upsert(
            articles,
            on_conflict="url",
            ignore_duplicates=True
        ).execute()
        print(f"✅ {len(articles)} 件の記事保存処理を実行しました。")
    except Exception as e:
        print(f"記事保存時にエラーが発生しました: {e}")


def get_article_by_id(article_id: int) -> Dict[str, Any] | None:
    response = (
        supabase_anon.table("articles")
        .select("id, title, url, summary")
        .eq("id", article_id)
        .maybe_single()
        .execute()
    )
    return response.data


def save_article_url_as_important(user_id: str, url: str, title: str) -> Dict[str, Any]:
    """Save a user-provided HTTPS URL to the important articles list."""
    article_fields = "id, title, url, summary, created_at"

    # 1. articles テーブルに同じ URL がすでにあるか確認
    lookup = (
        supabase_anon.table("articles")
        .select(article_fields)
        .eq("url", url)
        .limit(1)
        .execute()
    )
    existing_rows = getattr(lookup, "data", None) or []

    if existing_rows:
        article = existing_rows[0]
    else:
        # なければ articles に記事マスターを新規作成して id を取得
        inserted = (
            supabase_anon.table("articles")
            .insert({"url": url, "title": title})
            .execute()
        )
        inserted_rows = getattr(inserted, "data", None) or []
        if not inserted_rows:
            raise RuntimeError("記事マスターを保存できませんでした")
        article = inserted_rows[0]

    # 2. user_articles に (user_id, article_id) で upsert（存在すれば更新、なければ挿入）
    now_iso = datetime.now(timezone.utc).isoformat()
    user_article_res = (
        supabase_anon.table("user_articles")
        .upsert(
            {
                "user_id": user_id,
                "article_id": article["id"],
                "status": "important",
                "updated_at": now_iso,
            },
            on_conflict="user_id,article_id",
        )
        .execute()
    )
    saved_rows = getattr(user_article_res, "data", None) or []
    if not saved_rows:
        raise RuntimeError("ユーザーの記事ステータスを保存できませんでした")

    # 呼び出し元が使いやすいように articles の情報と status を合体して返す
    return {
        **article,
        "status": saved_rows[0]["status"],
        "updated_at": saved_rows[0]["updated_at"],
    }

def update_article_title(article_id: int, title: str) -> Dict[str, Any] | None:
    """Update an article title and invalidate its embedding for later rebuilding."""
    (
        supabase_anon.table("articles")
        .update({"title": title, "embedding": None})
        .eq("id", article_id)
        .execute()
    )
    response = (
        supabase_anon.table("articles")
        .select("id, title, url, summary, save_type, user_note, created_at")
        .eq("id", article_id)
        .limit(1)
        .execute()
    )
    rows = getattr(response, "data", None) or []
    if not rows:
        return None
    article = rows[0]
    article.pop("embedding", None)
    return article


def get_articles(limit: int = 100, unhandled_only: bool = True) -> List[Dict[str, Any]]:
    """
    Supabaseの `articles` テーブルから、最新順（created_at desc）で最大100件取得する。
    """
    try:
        query = supabase_anon.table("articles").select("*")
        if unhandled_only:
            query = query.is_("save_type", "null")
        response = (
            query
            .order("created_at", desc=True)
            .limit(limit)
            .execute()
        )
        return response.data or []
    except Exception as e:
        print(f"記事取得時にエラーが発生しました: {e}")
        return []


def get_top_scored_articles(limit: int = 100, unhandled_only: bool = True) -> List[Dict[str, Any]]:
    """互換性のためのエイリアス。最新順で取得する。"""
    return get_articles(limit=limit, unhandled_only=unhandled_only)


def get_important_articles(db: Client, user_id: str) -> List[Dict[str, Any]]:
    try:
        response = (
            db.table("user_articles")
            .select("status, updated_at, articles(*)")
            .eq("user_id", user_id)
            .eq("status", "important")
            .order("updated_at", desc=True)
            .execute()
        )
        rows = response.data or []
        result = []
        for row in rows:
            article = row.get("articles")
            if article:
                article["status"] = row["status"]
                result.append(article)
        return result
    except Exception as e:
        print(f"重要記事取得時にエラーが発生しました: {e}")
        return []


def update_article_user_state(
    article_id: int,
    save_type: str | None,
    user_note: str | None,
) -> Dict[str, Any] | None:
    """記事の保存タイプと自分用メモを更新する。"""
    response = (
        supabase_anon.table("articles")
        .update({"save_type": save_type, "user_note": user_note})
        .eq("id", article_id)
        .execute()
    )
    return response.data[0] if response.data else None


def get_articles_for_embedding(rebuild: bool = False) -> List[Dict[str, Any]]:
    """Get articles needing embeddings, or all articles when rebuilding."""
    query = (
        supabase_anon.table("articles")
        .select("id, title, summary, url, embedding")
        .order("id")
    )
    if not rebuild:
        query = query.is_("embedding", "null")
    response = query.execute()
    return response.data or []


def save_article_embedding(article_id: int, embedding: List[float]) -> None:
    supabase_anon.table("articles").update({"embedding": embedding}).eq("id", article_id).execute()


def search_similar_articles(
    embedding: List[float], limit: int = 10, threshold: float = 0.0
) -> List[Dict[str, Any]]:
    response = supabase_anon.rpc(
        "match_articles",
        {
            "query_embedding": embedding,
            "match_threshold": threshold,
            "match_count": limit,
        },
    ).execute()
    return response.data or []


def vectorize_unembedded_articles(batch_size: int = 50) -> Dict[str, Any]:
    """
    未ベクトル化の記事を自動検出して Gemini Embedding を生成・保存する。
    RAGパイプラインの自動化処理として利用。
    """
    from ai import build_article_embedding_text, create_embedding

    pending = get_articles_for_embedding(rebuild=False)[:batch_size]
    if not pending:
        return {"processed": 0, "failed_ids": []}

    processed = 0
    failed_ids = []
    for article in pending:
        article_id = article["id"]
        try:
            embed_text = build_article_embedding_text(article)
            if not embed_text.strip():
                continue
            embedding = create_embedding(embed_text)
            save_article_embedding(article_id, embedding)
            processed += 1
        except Exception as e:
            print(f"記事ID {article_id} のベクトル化に失敗: {e}")
            failed_ids.append(article_id)

    print(f"✅ {processed} 件の記事をベクトル化しました（失敗: {len(failed_ids)} 件）")
    return {"processed": processed, "failed_ids": failed_ids}



def get_user_context(authorization: str = Header(None)) -> Dict[str, Any]:
    """唯一のユーザーコンテクストを取得する。未作成なら空の初期値を返す。"""
    print("Fetching user context from Supabase...")
    
    if not authorization:
        raise HTTPException(status_code=401, detail="認証トークンがありません")

    try:
        token = authorization.replace("Bearer ", "")
        user_response = supabase_admin.auth.get_user(token)
        user_id = user_response.user.id
        
        response = (
            supabase_admin.table("profile")
            .select("career_goal, current_actions, interests, worries")
            .eq("id", user_id)
            .maybe_single()
            .execute()
        )
        
        # データが存在しない場合は空の構造を返す
        if not response.data:
            return {
                "career_goal": "",
                "interests": "",
                "current_actions": "",
                "worries": ""
            }
            
        return response.data

    except Exception as e:
        print(f"Error fetching user context: {e}")
        raise HTTPException(status_code=500, detail=f"取得に失敗しました: {str(e)}")


def save_user_context(context,authorization: str = Header(None)):
    """唯一のユーザーコンテクストを作成または更新する。"""
    print(f"Saving user context: {context}")
    if not authorization:
        raise HTTPException(status_code=401, detail="認証トークンがありません")
   
    # "Bearer <token>" からトークン部分だけを抜き出す
    token = authorization.replace("Bearer ", "")
    try:
        # Supabase Authにトークンを投げて、ログイン中のユーザー情報を取得する
        user_response = supabase_admin.auth.get_user(token)
        user_id = user_response.user.id
    except Exception as e:
        raise HTTPException(status_code=401, detail=f"認証に失敗しました: {e}")

    
    payload = {**context, "id": user_id}  # ユーザーIDを含めて保存
    try:
        supabase_admin.table("profile").upsert(payload, on_conflict="id").execute()
        return get_user_context(token=token)
    except Exception as e:
        print(f"Error saving user context: {e}")
    
