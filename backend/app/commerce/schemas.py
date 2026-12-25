"""Typed outputs. The MCP server publishes these as each tool's outputSchema."""
from __future__ import annotations

from pydantic import BaseModel, Field


class DishOut(BaseModel):
    dish_id: str
    name: str
    price: int = Field(description="Rupees")
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    rating: float
    prep_minutes: int
    eta_minutes: int = Field(description="prep time + travel to the user's address")
    safe_for_you: bool = True
    unsafe_reason: str | None = None


class RestaurantOut(BaseModel):
    restaurant_id: str
    name: str
    cuisine: str
    rating: float
    price_band: int
    is_open: bool
    distance_km: float
    matching_dishes: list[DishOut] = Field(default_factory=list)
    matching_dish_count: int = 0


class SearchOut(BaseModel):
    city: str
    diet_applied: str
    allergens_excluded: list[str]
    restaurants: list[RestaurantOut]
    total_matches: int
    note: str = ""


class MenuOut(BaseModel):
    restaurant_id: str
    name: str
    cuisine: str
    rating: float
    is_open: bool
    dishes: list[DishOut]
    hidden_unsafe_count: int = Field(description="Dishes left out because of diet or allergens")


class CartLineOut(BaseModel):
    dish_id: str
    name: str
    quantity: int
    unit_price: int
    line_total: int
    added_by: str = ""


class CartOut(BaseModel):
    restaurant_id: str | None = None
    restaurant_name: str | None = None
    items: list[CartLineOut] = Field(default_factory=list)
    total: int = 0
    budget: int
    over_budget: bool = False
    eta_minutes: int | None = None


class PreviewOut(BaseModel):
    confirmation_id: str
    expires_at: str
    cart: CartOut
    delivery_address: str
    requires_large_order_ack: bool = Field(
        description="True above the large-order limit: ask the user a second time")
    warnings: list[str] = Field(default_factory=list)
    next_step: str


class OrderOut(BaseModel):
    order_id: str
    status: str
    restaurant_name: str
    items: list[CartLineOut]
    total: int
    delivery_address: str
    eta_minutes: int
    placed_at: str
    history: list[dict]
    can_cancel: bool
