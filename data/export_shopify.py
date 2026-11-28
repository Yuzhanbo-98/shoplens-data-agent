"""从 lumi-es-test 开发店导出商品结构（Admin GraphQL），写到 data/shopify_products.json。

只读、只导出商品和变体；订单不从店里拿，也绝不往店里写（订单在本地按同一结构生成，见 generate.py）。
导出后会在末尾补上两条本地专用的陷阱商品：已归档的 Bamboo Sunglasses 和零元赠品 Gift Tote Bag。

环境变量：SHOPIFY_STORE_DOMAIN，以及 SHOPIFY_CLIENT_ID + SHOPIFY_CLIENT_SECRET（client credentials）
或 SHOPIFY_ADMIN_TOKEN。需要 read_products（成本价需要 read_inventory）。
用法：python -m data.export_shopify
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import httpx

from core.config import ROOT, _load_dotenv

QUERY = """
query($cursor: String) {
  products(first: 50, after: $cursor) {
    pageInfo { hasNextPage endCursor }
    nodes {
      legacyResourceId title productType vendor status
      variants(first: 100) { nodes { legacyResourceId title sku price inventoryItem { unitCost { amount } } } }
    }
  }
}"""


def token(client: httpx.Client, domain: str) -> str:
    if os.environ.get("SHOPIFY_ADMIN_TOKEN"):
        return os.environ["SHOPIFY_ADMIN_TOKEN"]
    r = client.post(f"https://{domain}/admin/oauth/access_token",
                    data={"grant_type": "client_credentials", "client_id": os.environ["SHOPIFY_CLIENT_ID"],
                          "client_secret": os.environ["SHOPIFY_CLIENT_SECRET"]})
    r.raise_for_status()
    return r.json()["access_token"]


def export() -> list[dict]:
    _load_dotenv(ROOT / ".env")
    domain = os.environ["SHOPIFY_STORE_DOMAIN"]
    version = os.environ.get("SHOPIFY_API_VERSION", "2025-10")
    client = httpx.Client(timeout=30)
    headers = {"X-Shopify-Access-Token": token(client, domain), "Content-Type": "application/json"}
    rows, cursor = [], None
    while True:
        r = client.post(f"https://{domain}/admin/api/{version}/graphql.json", headers=headers,
                        json={"query": QUERY, "variables": {"cursor": cursor}})
        r.raise_for_status()
        body = r.json()
        if body.get("errors"):
            raise RuntimeError(body["errors"])
        page = body["data"]["products"]
        for p in page["nodes"]:
            for i, v in enumerate(p["variants"]["nodes"], 1):
                price = float(v["price"])
                cost = (v.get("inventoryItem") or {}).get("unitCost") or {}
                rows.append({"product_id": int(p["legacyResourceId"]), "variant_id": int(v["legacyResourceId"]),
                             "title": p["title"], "variant_title": v["title"], "product_type": p["productType"],
                             "vendor": p["vendor"], "sku": v["sku"] or f"p{p['legacyResourceId']}-v{i}",
                             "price": price, "cost": float(cost["amount"]) if cost.get("amount") else round(price * 0.4, 2),
                             "status": p["status"].lower()})
        if not page["pageInfo"]["hasNextPage"]:
            break
        cursor = page["pageInfo"]["endCursor"]
    rows += [
        {"product_id": 9001, "variant_id": 900101, "title": "Bamboo Sunglasses", "variant_title": "Tortoise",
         "product_type": "Accessories", "vendor": "Lumi Home & Style", "sku": "p9001-v1", "price": 24.0,
         "cost": 6.0, "status": "archived"},
        {"product_id": 9002, "variant_id": 900201, "title": "Gift Tote Bag", "variant_title": "Default",
         "product_type": "Gift", "vendor": "Lumi Home & Style", "sku": "GIFT-TOTE", "price": 0.0,
         "cost": 1.2, "status": "active"},
    ]
    return rows


if __name__ == "__main__":
    out = Path(__file__).resolve().parent / "shopify_products.json"
    rows = export()
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"导出 {len(rows)} 个变体到 {out}。重新生成数据库：python -m data.generate")
