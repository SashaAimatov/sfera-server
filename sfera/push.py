import json
from config import VAPID_PRIVATE_KEY, VAPID_PUBLIC_KEY, VAPID_SUBJECT
from database import get_db
try:
    from pywebpush import WebPushException, webpush
except Exception:
    webpush = None

def send_push_to_user(user_id: int, title: str, body: str, url: str = "./"):
    if not webpush or not VAPID_PUBLIC_KEY or not VAPID_PRIVATE_KEY: return
    payload = json.dumps({"title":title,"body":body,"url":url})
    conn = get_db()
    subs = conn.execute("SELECT id,endpoint,p256dh,auth FROM push_subscriptions WHERE user_id=?",(user_id,)).fetchall()
    expired=[]
    for sub in subs:
        try:
            webpush(subscription_info={"endpoint":sub["endpoint"],"keys":{"p256dh":sub["p256dh"],"auth":sub["auth"]}},
                    data=payload, vapid_private_key=VAPID_PRIVATE_KEY, vapid_claims={"sub":VAPID_SUBJECT})
        except WebPushException as e:
            st = getattr(e.response, "status_code", None)
            if st in (404,410): expired.append(sub["id"])
        except Exception: pass
    if expired:
        q=",".join("?" for _ in expired)
        conn.execute(f"DELETE FROM push_subscriptions WHERE id IN ({q})", expired); conn.commit()
    conn.close()
