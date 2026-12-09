from typing import List, Optional, Union
from pydantic import BaseModel, Field
from datetime import datetime

class HistoryDeal(BaseModel):
    deal_ticket: int
    order_ticket: int = 0
    position_ticket: int = 0
    symbol: str
    side: str
    volume: float
    open_price: float
    close_price: float
    sl: float = 0.0
    tp: float = 0.0
    profit: float
    commission: float
    swap: float
    # True only when entry-side charges were found and allocated by the EA.
    commission_complete: bool = False
    comment: Optional[str] = ""
    magic: Optional[int] = None
    command_id: Optional[str] = None
    strategy_name: Optional[str] = None
    # 🛠️ السر هنا: السماح للباك إند بقبول التاريخ كنص أو كـ رقم أو كـ datetime
    open_time: Union[str, datetime, int, float] 
    close_time: Union[str, datetime, int, float]

class HistorySyncRequest(BaseModel):
    account_number: int = Field(gt=0)
    broker: str = Field(min_length=1, max_length=128)
    server: str = Field(min_length=1, max_length=128)
    ea_id: str
    magic: int
    deals: List[HistoryDeal]
