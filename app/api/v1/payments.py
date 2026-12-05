"""支付相关接口（层级 1 模拟）：下单 → 模拟收银台 → 支付回调 → 已支付。

真实支付时把 app/utils/payment.py 的 MockPaymentProvider 换成真实渠道即可，
本路由的下单/查询/回调结构与幂等语义保持不变。
"""
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.api.dependencies import get_current_user
from app.models.user import User
from app.utils import payment

router = APIRouter(prefix="/payments", tags=["支付"])


class OrderCreate(BaseModel):
    title: str = Field(default="旅行订单", max_length=100)
    amount: int = Field(..., ge=0, description="金额，单位：分（1 元 = 100 分）")


@router.post("/orders")
async def create_order(body: OrderCreate, user: User = Depends(get_current_user)):
    """下单：创建一笔待支付订单，返回模拟收银台链接 pay_url。"""
    return payment.create_order(user.id, body.title, body.amount)


@router.get("/orders")
async def my_orders(user: User = Depends(get_current_user)):
    """我的订单列表。"""
    return payment.list_orders(user.id)


@router.get("/orders/{order_id}")
async def order_detail(order_id: str, user: User = Depends(get_current_user)):
    order = payment.get_order(order_id, user.id)
    if not order:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="订单不存在")
    return order


@router.post("/orders/{order_id}/mock-pay")
async def mock_pay(order_id: str, user: User = Depends(get_current_user)):
    """模拟支付成功（等价于支付平台回调）。幂等：重复调用结果一致。"""
    order = payment.mock_pay(order_id, user.id)
    if not order:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="订单不存在")
    return order