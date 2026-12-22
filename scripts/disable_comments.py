#!/usr/bin/env python3
"""アカウントの全投稿のコメントをオフにする（過去分の一括処理）。

投稿(POST /media, /media_publish)・コメントの削除・ユーザーのブロックは一切しない。
使う書き込みは POST /<IG_MEDIA_ID>?comment_enabled=false だけ。

モード（第1引数）:
  check  読み取りのみ。全投稿を取得し、件数・コメントがオンの件数・
         コメント読み取り権限の有無（HTTPの成否だけ。中身は出さない）を表示する
  one    コメントがオンの最新1本だけオフにし、is_comment_enabled が false に
         なったことを確認する（false にならなければ失敗終了）
  all    コメントがオンの投稿を全部オフにし、全件を取得し直して確認する

出力にトークン・コメントした人の名前・コメント本文は出さない。

環境変数: IG_ACCESS_TOKEN / IG_USER_ID（必須）
"""

import json
import os
import sys
import time
import urllib.error
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import publish_reel as P  # noqa: E402

FIELDS = "id,timestamp,media_product_type,is_comment_enabled"


def api_error_text(exc):
    """エラーを、トークンを含まない短い文字列にする。"""
    if isinstance(exc, urllib.error.HTTPError):
        try:
            err = json.loads(exc.read().decode("utf-8", "replace")).get("error", {})
        except Exception:
            err = {}
        return (f"HTTP {exc.code} type={err.get('type')} code={err.get('code')} "
                f"subcode={err.get('error_subcode')} message={err.get('message')}")
    return f"{type(exc).__name__}"


def list_all_media(ig_user_id, token):
    """ページ送りで最後まで取得する。paging.next のURLにはトークンが入るので使わず、
    cursors.after で次ページを取る。"""
    items, after, pages = [], None, 0
    while True:
        q = {"fields": FIELDS, "limit": "50", "access_token": token}
        if after:
            q["after"] = after
        res = P.http_json(f"{P.GRAPH_BASE}/{ig_user_id}/media?{urllib.parse.urlencode(q)}")
        items.extend(res.get("data") or [])
        pages += 1
        after = ((res.get("paging") or {}).get("cursors") or {}).get("after")
        if not (res.get("paging") or {}).get("next") or not after:
            break
        if pages > 200:
            raise RuntimeError("ページ送りが200ページを超えました（異常）")
    return items, pages


def get_state(media_id, token):
    res = P.http_json(f"{P.GRAPH_BASE}/{media_id}?fields=is_comment_enabled&access_token={token}")
    return res.get("is_comment_enabled")


def set_off(media_id, token):
    """success が返った後、実際に false になったかを GET で確かめる。"""
    res = P.http_json(
        f"{P.GRAPH_BASE}/{media_id}",
        data={"comment_enabled": "false", "access_token": token},
        method="POST",
    )
    ok_flag = res.get("success") is True
    state = get_state(media_id, token)
    return ok_flag, state


def summarize(items):
    on = [m for m in items if m.get("is_comment_enabled") is not False]
    unknown = [m for m in items if "is_comment_enabled" not in m]
    return len(items), len(on), len(unknown), on


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "check"
    token = os.environ.get("IG_ACCESS_TOKEN")
    uid = os.environ.get("IG_USER_ID")
    if mode not in ("check", "one", "all") or not token or not uid:
        print("使い方: disable_comments.py check|one|all（IG_ACCESS_TOKEN / IG_USER_ID が必要）",
              file=sys.stderr)
        sys.exit(2)

    try:
        items, pages = list_all_media(uid, token)
    except Exception as exc:
        print(f"NG 投稿の一覧取得に失敗: {api_error_text(exc)}")
        sys.exit(1)
    total, on_n, unknown_n, on = summarize(items)
    print(f"OK 投稿一覧: 総数={total} ページ数={pages} "
          f"コメントON={on_n} （is_comment_enabled が返らなかった件数={unknown_n}）")

    if mode == "check":
        # コメント読み取り権限（中身は読み捨てる。出力するのはHTTPの成否だけ）
        if items:
            try:
                P.http_json(f"{P.GRAPH_BASE}/{items[0]['id']}/comments?fields=id&limit=1"
                            f"&access_token={token}")
                print("OK コメント読み取り: 成功（コメント管理系の権限あり）")
            except Exception as exc:
                print(f"NG コメント読み取り: {api_error_text(exc)}")
        return

    if unknown_n:
        print("NG is_comment_enabled が取れない投稿があります。止めます。")
        sys.exit(1)
    if not on:
        print("OK コメントがオンの投稿はありません。何もしません。")
        return

    if mode == "one":
        target = on[0]
        try:
            ok_flag, state = set_off(target["id"], token)
        except Exception as exc:
            print(f"NG 1本だけオフ: {api_error_text(exc)}")
            sys.exit(1)
        print(f"success={ok_flag} 確認後の is_comment_enabled={state}")
        if state is False:
            print("OK 1本だけオフにして false を確認")
            return
        print("NG success でも false になりませんでした。ここで止めます。")
        sys.exit(1)

    # all
    failed = 0
    for i, m in enumerate(on, 1):
        try:
            ok_flag, state = set_off(m["id"], token)
        except Exception as exc:
            failed += 1
            print(f"NG [{i}/{len(on)}] 失敗: {api_error_text(exc)}")
            time.sleep(1)
            continue
        if state is not False:
            failed += 1
            print(f"NG [{i}/{len(on)}] success={ok_flag} だが is_comment_enabled={state}")
        time.sleep(0.3)
    print(f"処理: 対象={len(on)} 失敗={failed}")

    items2, pages2 = list_all_media(uid, token)
    total2, on_n2, unknown_n2, _ = summarize(items2)
    print(f"{'OK' if on_n2 == 0 and unknown_n2 == 0 and total2 == total else 'NG'} "
          f"取得し直し: 総数={total2} ページ数={pages2} コメントON={on_n2} "
          f"（is_comment_enabled 不明={unknown_n2}）")
    if on_n2 or unknown_n2 or failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
