#!/usr/bin/env python3
"""Samsun Doktorum Instagram günlük paylaşım.

Kullanım:
  python3 .instagram/publish.py post      # sıradaki postu paylaşır
  python3 .instagram/publish.py story     # bugünün story'sini paylaşır
  python3 .instagram/publish.py status    # sırayı ve görsel adreslerini kontrol eder (paylaşmaz)
  python3 publish.py ozel <dosya.jpg> story   # özel gün görselini paylaşır
  2. dönem (plan.json "seri2", 15.12.2026–14.02.2027): post ve story tarihe göre seçilir; .mp4 olanlar Reels olarak paylaşılır.
  python3 publish.py kstory | kpost           # doktor kampanyası (her gün ~18:00 story, ~20:00 post)
  ... --dry                               # paylaşmadan ne yapılacağını gösterir
  ... --force                             # skip_dates'e rağmen paylaşır

Erişim anahtarı ortamın ağ ayarlarında saklıdır; graph.facebook.com isteklerine
proxy tarafından eklenir. Bu dosyada ya da depoda anahtar yoktur.
"""
import datetime as dt
import json
import os
import subprocess
import sys
import time
import urllib.parse
import zoneinfo

API = "https://graph.facebook.com/v21.0"
HERE = os.path.dirname(os.path.abspath(__file__))
PLAN = json.load(open(os.path.join(HERE, "plan.json"), encoding="utf-8"))
TZ = zoneinfo.ZoneInfo(PLAN["timezone"])
IG = PLAN["ig_user_id"]


def curl(method, url, data=None):
    cmd = ["curl", "-sS", "--max-time", "60", "-X", method, url]
    for k, v in (data or {}).items():
        cmd += ["--data-urlencode", f"{k}={v}"]
    out = subprocess.run(cmd, capture_output=True, text=True)
    try:
        body = json.loads(out.stdout or "{}")
    except json.JSONDecodeError:
        body = {"raw": out.stdout[:500], "stderr": out.stderr[:300]}
    if isinstance(body, dict) and "error" in body:
        raise RuntimeError(f"Instagram hatası: {body['error'].get('message')} ({body['error'].get('code')})")
    return body


def head_ok(url):
    out = subprocess.run(["curl", "-sS", "-o", "/dev/null", "-w", "%{http_code} %{content_type}", "--max-time", "60", url],
                         capture_output=True, text=True).stdout
    return out.startswith("200") and ("image/jpeg" in out or url.endswith(".mp4")), out


def seri2_item(kind):
    """2. dönem (tarihe bağlı) plan: bugünün post/story'si, yoksa None."""
    k = PLAN.get("seri2")
    if not k:
        return None, False
    today = dt.datetime.now(TZ).date().isoformat()
    active = k["start"] <= today <= k["end"]
    for it in k[kind]:
        if it["date"] == today:
            return it, active
    return None, active


def first_line(s):
    return (s or "").strip().split("\n")[0].strip()


def next_post():
    media = curl("GET", f"{API}/{IG}/media?fields=caption,timestamp&limit=100").get("data", [])
    done = {first_line(m.get("caption")) for m in media}
    for p in PLAN["posts"]:
        if first_line(p["caption"]) not in done:
            return p, media
    return None, media


def today_story():
    start = dt.date.fromisoformat(PLAN["story_start"])
    idx = (dt.datetime.now(TZ).date() - start).days
    return (PLAN["stories"][idx] if 0 <= idx < len(PLAN["stories"]) else None), idx


def publish(image_url, caption=None, story=False, dry=False):
    ok, info = head_ok(image_url)
    if not ok:
        raise RuntimeError(f"Dosya açılamıyor ({info}): {image_url} — samsundoktorum-instagram deposunda var mı?")
    if dry:
        return "(deneme — paylaşılmadı)"
    reel = image_url.endswith(".mp4")
    data = {"video_url": image_url, "media_type": "REELS", "share_to_feed": "true", "caption": caption} if reel else {"image_url": image_url}
    if reel:
        pass
    elif story:
        data["media_type"] = "STORIES"
    else:
        data["caption"] = caption
    cid = curl("POST", f"{API}/{IG}/media", data)["id"]
    for _ in range(90 if reel else 30):  # işlenene kadar bekle (görsel ~2,5 dk, reels ~7,5 dk)
        st = curl("GET", f"{API}/{cid}?fields=status_code,status").get("status_code")
        if st == "FINISHED":
            break
        if st in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"Instagram görseli işleyemedi: {st}")
        time.sleep(5)
    mid = curl("POST", f"{API}/{IG}/media_publish", {"creation_id": cid})["id"]
    link = curl("GET", f"{API}/{mid}?fields=permalink").get("permalink", "")
    return f"paylaşıldı: {mid} {link}"


def main():
    what = sys.argv[1] if len(sys.argv) > 1 else "status"
    dry = "--dry" in sys.argv
    base = PLAN["image_base"]
    today = dt.datetime.now(TZ).date().isoformat()
    if what in ("post", "story") and not dry and "--force" not in sys.argv and today in PLAN.get("skip_dates", {}).get(what, []):
        print(f"Bugünün {what} paylaşımı daha önce elle/erken yapıldı; bugün otomatik paylaşım yok.")
        return 0
    if what == "post" and PLAN.get("seri2") and seri2_item("posts")[1]:
        it, _ = seri2_item("posts")
        if not it:
            print("Bugün için planda post yok.")
            return 0
        media = curl("GET", f"{API}/{IG}/media?fields=caption&limit=50").get("data", [])
        if first_line(it["caption"]) in {first_line(m.get("caption")) for m in media}:
            print("Bugünün postu zaten paylaşılmış; tekrar paylaşılmadı.")
            return 0
        f = it.get("video") or it["image"]
        print(f"{'Reels' if it.get('video') else 'Post'} {it['date']} ({f}): {first_line(it['caption'])}")
        print(publish(base + f, it["caption"], dry=dry))
    elif what == "story" and PLAN.get("seri2") and seri2_item("stories")[1]:
        it, _ = seri2_item("stories")
        if not it:
            print("Bugün için planda story yok.")
            return 0
        recent = curl("GET", f"{API}/{IG}/stories?fields=timestamp").get("data", [])
        now = dt.datetime.now(dt.timezone.utc)
        if any(now - dt.datetime.strptime(r["timestamp"], "%Y-%m-%dT%H:%M:%S%z") < dt.timedelta(minutes=20) for r in recent):
            print("Son 20 dakikada zaten bir story paylaşılmış; tekrar paylaşılmadı.")
            return 0
        print(f"Story {it['date']} ({it['image']})")
        print(publish(base + it["image"], story=True, dry=dry))
    elif what == "post":
        p, _ = next_post()
        if not p:
            print("BİTTİ: Plandaki tüm postlar paylaşılmış (2. dönem 14 Şubat 2027'de bitti). Yeni içerik eklenmeli.")
            return 0
        n = PLAN["posts"].index(p) + 1
        print(f"Post {n}/{len(PLAN['posts'])} ({p['image']}): {first_line(p['caption'])}")
        print(publish(base + p["image"], p["caption"], dry=dry))
    elif what == "ozel":
        # Özel gün paylaşımı: python3 publish.py ozel <dosya.jpg> story|post ["açıklama"]
        img, kind = sys.argv[2], (sys.argv[3] if len(sys.argv) > 3 else "story")
        print(f"Özel {kind}: {img}")
        print(publish(base + img, sys.argv[4] if len(sys.argv) > 4 else None, story=(kind == "story"), dry=dry))
    elif what in ("kstory", "kpost"):
        # Doktorlara yönelik kampanya: start tarihinden itibaren her gün 1 story (~18:00) ve 1 post (~20:00)
        k = PLAN.get("kampanya")
        idx = (dt.datetime.now(TZ).date() - dt.date.fromisoformat(k["start"])).days if k else -1
        items = k[("stories" if what == "kstory" else "posts")] if k else []
        if idx >= len(items):
            print("KAMPANYA BİTTİ: kampanyadaki tüm görseller paylaşıldı.")
            return 0
        if idx < 0:
            print(f"Kampanya henüz başlamadı (başlangıç: {k['start'] if k else '-'}).")
            return 0
        it = items[idx]
        if what == "kpost":
            media = curl("GET", f"{API}/{IG}/media?fields=caption&limit=50").get("data", [])
            if first_line(it["caption"]) in {first_line(m.get("caption")) for m in media}:
                print("Bu kampanya postu zaten paylaşılmış; tekrar paylaşılmadı.")
                return 0
            print(f"Kampanya postu {idx + 1}/{len(items)} ({it['image']}): {first_line(it['caption'])}")
            print(publish(base + it["image"], it["caption"], dry=dry))
        else:
            recent = curl("GET", f"{API}/{IG}/stories?fields=timestamp").get("data", [])
            now = dt.datetime.now(dt.timezone.utc)
            if any(now - dt.datetime.strptime(r["timestamp"], "%Y-%m-%dT%H:%M:%S%z") < dt.timedelta(minutes=20) for r in recent):
                print("Son 20 dakikada zaten bir story paylaşılmış; tekrar paylaşılmadı.")
                return 0
            print(f"Kampanya story'si {idx + 1}/{len(items)} ({it['image']})")
            print(publish(base + it["image"], story=True, dry=dry))
    elif what == "story":
        s, idx = today_story()
        if not s:
            print(f"Bugün için story yok (gün {idx + 1}, planda {len(PLAN['stories'])} story var).")
            return 0
        recent = curl("GET", f"{API}/{IG}/stories?fields=timestamp").get("data", [])
        now = dt.datetime.now(dt.timezone.utc)
        if any(now - dt.datetime.strptime(r["timestamp"], "%Y-%m-%dT%H:%M:%S%z") < dt.timedelta(minutes=20) for r in recent):
            print("Son 20 dakikada zaten bir story paylaşılmış; tekrar paylaşılmadı.")
            return 0
        print(f"Story {idx + 1}/{len(PLAN['stories'])} ({s['image']})")
        print(publish(base + s["image"], story=True, dry=dry))
    else:
        acc = curl("GET", f"{API}/{IG}?fields=username,media_count,followers_count")
        print(f"Hesap: @{acc.get('username')} · {acc.get('media_count')} gönderi · {acc.get('followers_count')} takipçi")
        p, _ = next_post()
        s, idx = today_story()
        print("Sıradaki post:", p["image"] + " · " + first_line(p["caption"]) if p else "yok")
        print("Bugünün story'si:", s["image"] if s else f"yok (gün {idx + 1})")
        k = PLAN.get("seri2", {})
        print("2. dönem:", k.get("start"), "→", k.get("end"), "· bugünün postu:", (seri2_item("posts")[0] or {}).get("date", "yok"))
        files = [x.get("video") or x["image"] for x in k.get("posts", []) + k.get("stories", [])]
        bad = [f for f in files if not head_ok(base + f)[0]]
        print("Açılamayan görseller:", ", ".join(bad) if bad else "yok, hepsi erişilebilir")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # noqa: BLE001
        print("HATA:", e)
        sys.exit(1)
