"""Haohan Power / Geely Galaxy home charger API client (Python stdlib only).

The request signature scheme and renewal flow are reconstructed from the
official Galaxy mobile app / H5 bundle. Vendor endpoints may change at any
time; this integration is unofficial and provided as-is.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import json
import random
import time
import urllib.error
import urllib.request
import uuid

HOST = "sea-home-prod.haohanpower.tech"
BASE = f"https://{HOST}"
UA = (
    "GeelyGalaxy/2.1.0 (com.geelygalaxy.customer; build:20100122; "
    "iOS 27.2.1) Alamofire/5.11.1"
)

GALAXY_HOST = "galaxy-user-api.geely.com"
# Gateway key/secret embedded in the official Galaxy app bundle.
GALAXY_KEY = "204925390"
GALAXY_SECRET = "bVy52qsT6U5ElPOZN4vTkhnMdzedMjx6"
OAUTH_CLIENT_ID = "30000085"

# Default device fingerprint values; override with the values captured from
# your own login session for reliable token renewal.
DEFAULT_HW_DEVICE_ID = "4FF5636F-8D8C-4C14-88F4-756EDD34B2A2"


def _bearer(auth: str) -> str:
    return auth if auth.startswith("Bearer ") else "Bearer " + auth


def _device_headers(device_id: str, hw_device_id: str) -> dict:
    return {
        "appid": "galaxy-app",
        "appversion": "2.1.0",
        "gl_app_version": "2.1.0",
        "gl_app_build": "20100122",
        "platform": "IOS",
        "deviceType": "IOS",
        "devicetype": "IOS",
        "deviceid": device_id,
        "gl_dev_id": hw_device_id,
        "hardwaredeviceid": hw_device_id,
        "gl_dev_platform": "iOS",
        "gl_dev_brand": "Apple",
        "gl_dev_model": "iPhone 17 Pro",
        "devicemodel": "iPhone18,1",
        "gl_os_version": "27.2.1",
        "tenantid": "569001701001",
        "Accept-Language": "zh-CN,zh-Hans;q=0.9",
    }


def _galaxy_get(
    path: str,
    user_id: str,
    device_id: str,
    hw_device_id: str,
    token: str = "",
) -> dict:
    """Signed GET to galaxy-user-api.geely.com (Alibaba API gateway HMAC)."""
    nonce = str(uuid.uuid4()).upper()
    timestamp = str(int(time.time() * 1000))
    tz = dt.timezone(dt.timedelta(hours=8))
    date = dt.datetime.now(tz).strftime("%a, %d %b %Y %H:%M:%S GMT+8")
    accept = "application/json"
    ct = "application/json; charset=UTF-8"
    md5 = "1B2M2Y8AsgTpgAmY7PhCfg=="
    hdrs = [
        ("X-Ca-Key", GALAXY_KEY),
        ("X-Ca-Nonce", nonce),
        ("X-Ca-Signature-Method", "HmacSHA256"),
        ("X-Ca-Timestamp", timestamp),
        ("X-Ca-Version", "1"),
        ("gl_user_id", user_id),
    ]
    if token:
        hdrs.append(("token", token))
    lines = ["GET", accept, md5, ct, date] + [f"{k}:{v}" for k, v in hdrs] + [path]
    sig = base64.b64encode(
        hmac.new(GALAXY_SECRET.encode(), "\n".join(lines).encode(), hashlib.sha256).digest()
    ).decode()
    headers = {
        "Host": GALAXY_HOST,
        "User-Agent": "CA_iOS_SDK_2.0",
        "Accept": accept,
        "Content-Type": ct,
        "Date": date,
        "Content-MD5": md5,
        "X-Ca-Signature": sig,
        "X-Ca-Signature-Headers": ",".join(h[0] for h in hdrs),
    }
    headers.update(_device_headers(device_id, hw_device_id))
    headers.update(dict(hdrs))
    req = urllib.request.Request(f"https://{GALAXY_HOST}{path}", headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode())


def _login_post(path: str, payload: dict) -> dict:
    """Unauthenticated signed POST to sea-home-prod.haohanpower.tech (empty key)."""
    body = json.dumps(payload, ensure_ascii=False)
    accept = "application/json; charset=UTF-8"
    r1, r2 = 97, 20
    md5 = base64.b64encode(hashlib.md5(body.encode()).digest()).decode()
    ts = str(int(time.time() * 1000))
    nonce = str(uuid.uuid4()).upper()
    msg = "".join(["POST", "HmacSHA256", accept, md5, path, "", "", str(r1), str(r2), nonce, ts])
    sig = base64.b64encode(hmac.new(b"", msg.encode(), hashlib.sha256).digest()).decode()
    headers = {
        "accept": accept,
        "sign-method": "HmacSHA256",
        "content-md5": md5,
        "random1": str(r1),
        "random2": str(r2),
        "nonce": nonce,
        "timestamp": ts,
        "signature": sig,
        "ctoken": "",
        "authorization": "",
        "content-type": "application/json",
        "user-agent": UA,
        "host": HOST,
    }
    req = urllib.request.Request(BASE + path, data=body.encode(), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode())


def jwt_expiry(auth: str) -> float:
    """Return JWT exp timestamp, or 0 on parse failure."""
    try:
        part = auth.split(" ", 1)[-1].split(".")[1]
        part += "=" * (-len(part) % 4)
        return float(json.loads(base64.urlsafe_b64decode(part)).get("exp", 0))
    except Exception:
        return 0.0


def renew_credentials(conf: dict) -> dict:
    """Unattended renewal: refreshToken -> centerToken -> oauth code -> authToken -> JWT+ctoken.

    Requires ``refresh_token``, ``user_id`` and ``device_id`` in ``conf``.
    Mutates and returns ``conf``; caller is responsible for persisting it.
    """
    refresh_token = conf.get("refresh_token")
    user_id = conf.get("user_id")
    device_id = conf.get("device_id")
    hw_device_id = conf.get("hw_device_id") or DEFAULT_HW_DEVICE_ID
    if not refresh_token or not user_id or not device_id:
        raise RuntimeError(
            "refresh_token, user_id and device_id are required for auto-renewal"
        )
    source_type_key = conf.get("source_type_key", "0010000")

    # 1. refresh centerToken (slides refreshToken validity by 7 days)
    p = f"/api/v1/login/refresh?deviceId={device_id}&deviceType=IOS&refreshToken={refresh_token}"
    r = _galaxy_get(p, user_id, device_id, hw_device_id)
    if r.get("code") != "success":
        raise RuntimeError(f"refresh failed: {r.get('code')} {r.get('message')}")
    dto = r["data"]["centerTokenDto"]
    center_token = dto["token"]
    conf["refresh_token"] = dto.get("refreshToken") or refresh_token
    conf["refresh_expire_at"] = dto.get("refreshExpireAt")

    # 2. OAuth authorization code
    p = f"/api/v1/oauth2/code?client_id={OAUTH_CLIENT_ID}&response_type=code&scope=snsapiUserinfo,snsapiMobile"
    r = _galaxy_get(p, user_id, device_id, hw_device_id, token=center_token)
    if r.get("code") != "success" or not (r.get("data") or {}).get("code"):
        raise RuntimeError(f"oauth code failed: {r.get('code')} {r.get('message')}")
    code = r["data"]["code"]

    # 3. Exchange code for haohan authToken
    r = _login_post("/app/login/v1/getTokenByCode", {"code": code, "sourceTypeKey": source_type_key})
    if r.get("code") != "0":
        raise RuntimeError(f"getTokenByCode failed: {r.get('code')} {r.get('message')}")
    auth_token = r["data"]["authToken"]

    # 4. Exchange authToken for JWT authorization + ctoken (7 days)
    r = _login_post(
        "/app/login/v1/getJwtAuthorizationByToken",
        {"token": auth_token, "sourceTypeKey": source_type_key},
    )
    if r.get("code") != "0" or not (r.get("data") or {}).get("authorization"):
        raise RuntimeError(
            f"getJwtAuthorizationByToken failed: {r.get('code')} {r.get('message')}"
        )
    conf["authorization"] = _bearer(r["data"]["authorization"])
    conf["ctoken"] = r["data"]["ctoken"]
    conf["token_expire_at"] = jwt_expiry(conf["authorization"])
    conf["renewed_at"] = dt.datetime.now().isoformat(timespec="seconds")
    return conf


class HaohanApi:
    def __init__(
        self,
        auth: str,
        ctoken: str,
        provider_no: str,
        equipment_id: str,
        source_type_key: str = "0010000",
        conf: dict | None = None,
        on_renew=None,
    ):
        self.auth = _bearer(auth)
        self.ctoken = ctoken
        self.provider_no = provider_no
        self.equipment_id = equipment_id
        self.source_type_key = source_type_key
        self.conf = dict(conf or {})
        self.on_renew = on_renew

    def ensure_fresh(self) -> bool:
        """Renew automatically if JWT expires within 2 days or refresh is due."""
        conf = self.conf
        if not conf.get("refresh_token") or not conf.get("user_id") or not conf.get("device_id"):
            return False
        exp = jwt_expiry(self.auth)
        now = time.time()
        last = conf.get("last_refresh_check", 0)
        need_refresh = (exp - now < 2 * 86400) or (now - last > 86400)
        if not need_refresh:
            return False
        try:
            renew_credentials(conf)
            conf["last_refresh_check"] = now
            self.auth = _bearer(conf["authorization"])
            self.ctoken = conf["ctoken"]
            if self.on_renew:
                self.on_renew(dict(conf))
            return True
        except Exception as e:  # noqa: BLE001 - logged and retried on next poll
            import logging

            logging.getLogger(__name__).warning("haohan_evse: auto-renew failed: %s", e)
            return False

    def _sign(self, path: str, body: str) -> dict:
        r1 = random.randint(0, 100)
        r2 = random.randint(1, 30)
        x = 1 if (r1 & 1) else r2
        key = self.ctoken[x : x + r2]
        md5 = base64.b64encode(hashlib.md5(body.encode()).digest()).decode()
        ts = str(int(time.time() * 1000))
        nonce = str(uuid.uuid4())
        accept = "*/*"
        msg = "".join(
            [
                "POST", "HmacSHA256", accept, md5, path,
                self.auth, self.ctoken, str(r1), str(r2), nonce, ts,
            ]
        )
        sig = base64.b64encode(hmac.new(key.encode(), msg.encode(), hashlib.sha256).digest()).decode()
        return {
            "accept": accept,
            "sign-method": "HmacSHA256",
            "content-md5": md5,
            "random1": str(r1),
            "random2": str(r2),
            "nonce": nonce,
            "timestamp": ts,
            "signature": sig,
            "ctoken": self.ctoken,
            "authorization": self.auth,
            "content-type": "application/json",
            "user-agent": UA,
            "host": HOST,
        }

    def post(self, path: str, payload: dict) -> dict:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        req = urllib.request.Request(
            BASE + path, data=body.encode(), headers=self._sign(path, body), method="POST"
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            return {"code": str(e.code), "message": e.read().decode()[:300]}
        except Exception as e:  # noqa: BLE001
            return {"code": "ERR", "message": f"{type(e).__name__}: {e}"}

    def get_equipment_detail(self) -> dict:
        return self.post(
            "/app/equipment/v2/manage/getMyEquipmentDetail",
            {
                "equipmentId": self.equipment_id,
                "sourceTypeKey": self.source_type_key,
                "providerNo": self.provider_no,
            },
        )

    def get_order_calc(self, calc_type: int = 3) -> dict:
        return self.post(
            "/app/equipment/v2/charge/getChargeOrderCalc",
            {
                "calcType": calc_type,
                "providerNo": self.provider_no,
                "equipmentId": self.equipment_id,
                "sharedUserId": "",
            },
        )

    def get_orders(
        self, calc_type: int = 3, charge_time: str = "", page: int = 1, page_size: int = 20
    ) -> dict:
        return self.post(
            "/app/equipment/v2/charge/getChargeOrders",
            {
                "calcType": calc_type,
                "chargeTime": charge_time,
                "providerNo": self.provider_no,
                "equipmentId": self.equipment_id,
                "pageNum": page,
                "pageSize": page_size,
                "sharedUserId": "",
            },
        )

    def _control_charge(self, action: str) -> dict:
        """Send a cloud charging command using the same signed request scheme."""
        self.ensure_fresh()
        return self.post(
            f"/app/equipment/v2/charge/{action}",
            {
                "equipmentId": self.equipment_id,
                "providerNo": self.provider_no,
                "sourceTypeKey": self.source_type_key,
            },
        )

    def start_charge(self) -> dict:
        """Send the cloud start-charging command."""
        return self._control_charge("startCharge")

    def stop_charge(self) -> dict:
        """Send the cloud stop-charging command."""
        return self._control_charge("stopCharge")

    def _token_days_left(self):
        try:
            jwt_part = self.auth.split(" ", 1)[-1].split(".")[1]
            jwt_part += "=" * (-len(jwt_part) % 4)
            claims = json.loads(base64.urlsafe_b64decode(jwt_part))
            return round((claims.get("exp", 0) - time.time()) / 86400, 1)
        except Exception:
            return None

    def _fetch_order_pages(self, calc_type: int, charge_time: str, max_pages: int) -> list:
        orders = []
        for page in range(1, max_pages + 1):
            r = self.get_orders(calc_type, charge_time, page, 20)
            if r.get("code") != "0":
                break
            items = r.get("data", {}).get("resultList", [])
            orders.extend(items)
            pager = r.get("data", {}).get("pager") or {}
            if page >= (pager.get("totalPages") or 1) or not items:
                break
        return orders

    def fetch_status(self) -> dict:
        """Single cheap endpoint: device status + JWT expiry check."""
        self.ensure_fresh()
        return {
            "detail": self.get_equipment_detail(),
            "token_days_left": self._token_days_left(),
            "updated_at": dt.datetime.now().isoformat(timespec="seconds"),
        }

    def fetch_orders(self) -> dict:
        """Full cloud sync of yearly/monthly stats and charge order pages."""
        self.ensure_fresh()
        calc_year = self.get_order_calc(3)
        calc_month = self.get_order_calc(2)
        now = dt.datetime.now()
        year = str(now.year)
        month = f"{now.year}.{now.month:02d}"
        return {
            "calc_year": calc_year,
            "calc_month": calc_month,
            "orders_year": self._fetch_order_pages(3, year, 9),
            "orders_month": self._fetch_order_pages(2, month, 4),
            "updated_at": now.isoformat(timespec="seconds"),
        }

    def fetch_all(self) -> dict:
        """Fetch status, yearly/monthly stats and charge orders (full sync)."""
        status = self.fetch_status()
        orders = self.fetch_orders()
        return {**status, **orders}
