"""模拟支付（层级 1）：订单 + 模拟收银台 + 回调，跑通「下单→支付→回调→已支付」闭环。

⚠️ 这是**模拟**实现，不涉及真实扣款：
- 订单存进程内存（重启丢失），不建库表、不动数据库结构，避免影响既有功能。
- MockPaymentProvider 生成一个模拟收银台链接；「支付成功」由前端/回调触发。
- 真实支付（支付宝/微信）时，只需把 MockPaymentProvider 换成真实渠道实现，
  订单/回调/幂等的结构保持不变。
"""
import time
import uuid
from typing import Optional

from app.utils.logger import app_logger

# 订单内存存储：order_id -> order dict
_ORDERS: dict[str, dict] = {}

STATUS_PENDING = "pending"
STATUS_PAID = "paid"


class MockPaymentProvider:
    """模拟支付渠道：生成收银台链接、处理「支付成功」回调（幂等）。"""

    def create_payment(self, order: dict) -> str:
        # 真实场景这里会调用支付宝/微信「预下单」拿到支付链接/二维码
        return f"/pay/{order['order_id']}"

    def settle(self, order_id: str) -> Optional[dict]:
        """模拟用户完成支付（等价于支付平台异步回调）。幂等：已支付则原样返回。"""
        order = _ORDERS.get(order_id)
        if not order:
            return None
        if order["status"] == STATUS_PAID:
            return order
        order["status"] = STATUS_PAID
        order["paid_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        app_logger.info(f"💰 订单已支付: {order_id}（{order['amount']} 分）")
        return order


_provider = MockPaymentProvider()


def create_order(user_id: str, title: str, amount: int) -> dict:
    """下单：创建一笔待支付订单，返回含模拟收银台链接。"""
    order_id = uuid.uuid4().hex[:12]
    order = {
        "order_id": order_id,
        "user_id": str(user_id),
        "title": title or "旅行订单",
        "amount": max(0, int(amount)),          # 单位：分（1 元 = 100 分）
        "status": STATUS_PENDING,
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "paid_at": None,
    }
    _ORDERS[order_id] = order
    order = dict(order)
    order["pay_url"] = _provider.create_payment(order)
    return order


def get_order(order_id: str, user_id: str) -> Optional[dict]:
    order = _ORDERS.get(order_id)
    if order and order["user_id"] == str(user_id):
        return dict(order)
    return None


def list_orders(user_id: str) -> list[dict]:
    return [dict(o) for o in _ORDERS.values() if o["user_id"] == str(user_id)]


def mock_pay(order_id: str, user_id: str) -> Optional[dict]:
    """模拟支付成功（回调）。校验订单归属后标记已支付。"""
    order = _ORDERS.get(order_id)
    if not order or order["user_id"] != str(user_id):
        return None
    return _provider.settle(order_id)