import os
from supabase import create_client, Client
from supabase.lib.client_options import SyncClientOptions
from dotenv import load_dotenv
load_dotenv()  # .env を読み込む

SUPABASE_URL = os.environ.get("SUPABASE_URL")

# Supabaseクライアントのインスタンスを生成してエクスポート
supabase_anon: Client = create_client(
    SUPABASE_URL, 
    os.environ.get("SUPABASE_KEY")
)

supabase_admin: Client = create_client(
    SUPABASE_URL, 
    os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
)

def create_user_supabase_client(access_token: str) -> Client:
    """ユーザーのJWTをAuthorizationヘッダーに載せた専用クライアントを返す"""
    options = SyncClientOptions(
        headers={"Authorization": f"Bearer {access_token}"}
    )
    return create_client(SUPABASE_URL, os.environ.get("SUPABASE_KEY"), options=options)