from fastapi import FastAPI, Depends, Form, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware
from sqlalchemy.orm import Session
import models
from database import engine, SessionLocal
import auth
import httpx
import pymysql
from datetime import datetime

fax = FastAPI()

# ------------------- MySQL Setup -------------------
DB_USER = "root"
DB_PASSWORD = "3141592653"
DB_HOST = "127.0.0.1"
DB_PORT = 3306
DB_NAME = "grocery"

def get_connection():
    return pymysql.connect(
        host=DB_HOST,
        user=DB_USER,
        password=DB_PASSWORD,
        database=DB_NAME,
        port=DB_PORT,
        cursorclass=pymysql.cursors.DictCursor
    )

# Session middleware
fax.add_middleware(SessionMiddleware, secret_key="supersecret")

# Include auth router and create tables
fax.include_router(auth.router)
models.Base.metadata.create_all(bind=engine)

# Templates
templates = Jinja2Templates(directory="templates")

# DB dependency
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

db_dependency = Depends(get_db)

# ------------------- Authentication -------------------
def get_current_user(request: Request):
    username = request.session.get("user")
    if not username:
        request.session["error_message"] = "Please login to access that page"
        return None
    return username

# ------------------- Routes -------------------

# Login page
@fax.get("/", response_class=HTMLResponse)
def login_page(request: Request):
    msg = request.session.pop("error_message", "")
    return templates.TemplateResponse("login.html", {"request": request, "message": msg})

# Handle login
@fax.post("/login", response_class=HTMLResponse)
def login(request: Request, username: str = Form(...), password: str = Form(...), db: Session = db_dependency):
    from auth import authenticate_user
    user = authenticate_user(username, password, db)
    if not user:
        return templates.TemplateResponse("login.html", {"request": request, "message": "Wrong password or username"})
    request.session["user"] = user.username
    request.session["cart"] = {}  # Initialize cart
    return RedirectResponse("/list", status_code=302)

# Product list page
@fax.get("/list", response_class=HTMLResponse)
async def product_list(
    request: Request,
    category: str = None,
    username: str = Depends(get_current_user)
):
    if username is None:
        return RedirectResponse("/", status_code=302)

    async with httpx.AsyncClient() as client:
        response = await client.get("https://fakestoreapi.com/products")
        products = response.json()

    categories = sorted(set([p["category"] for p in products]))
    if category:
        products = [p for p in products if p["category"] == category]

    cart = request.session.get("cart", {})

    return templates.TemplateResponse("list.html", {
        "request": request,
        "username": username,
        "products": products,
        "categories": categories,
        "cart": cart
    })

# Update cart
@fax.post("/update_cart")
def update_cart(
    request: Request,
    product_id: str = Form(...),
    title: str = Form(...),
    price: float = Form(...),
    quantity: int = Form(...)
):
    cart = request.session.get("cart", {})

    if quantity > 0:
        cart[product_id] = {
            "title": title,
            "price": price,
            "quantity": quantity
        }
    elif product_id in cart:
        del cart[product_id]

    request.session["cart"] = cart

    return RedirectResponse(url="/list", status_code=303)

# Total page
@fax.get("/total", response_class=HTMLResponse)
def total_page(request: Request):
    username = request.session.get("user")
    if not username:
        request.session["error_message"] = "Please login to access that page"
        return RedirectResponse("/", status_code=302)

    cart = request.session.get("cart", {})

    selected_products = []
    total_amount = 0
    for pid, info in cart.items():
        subtotal = info["price"] * info["quantity"]
        selected_products.append({
            "id": pid,
            "title": info["title"],
            "price": info["price"],
            "quantity": info["quantity"],
            "subtotal": subtotal
        })
        total_amount += subtotal

    return templates.TemplateResponse("total.html", {
        "request": request,
        "username": username,
        "selected_products": selected_products,
        "total_amount": total_amount
    })

# Bill route
@fax.post("/bill")
def generate_bill(request: Request, phone_number: str = Form(...)):
    username = request.session.get("user")
    if not username:
        request.session["error_message"] = "Please login to access that page"
        return RedirectResponse("/", status_code=302)

    cart = request.session.get("cart", {})
    if not cart:
        return RedirectResponse("/total", status_code=302)

    total_amount = sum(item["price"] * item["quantity"] for item in cart.values())

    conn = get_connection()
    with conn.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO order_history (amount, phone_number, dateutc)
            VALUES (%s, %s, %s)
            """,
            (total_amount, request.session.get("phone_number", phone_number), datetime.utcnow())
        )
        conn.commit()
    conn.close()

    request.session["cart"] = {}  # clear cart after billing

    return RedirectResponse("/history", status_code=302)

# Order history
@fax.get("/history", response_class=HTMLResponse)
def order_history_page(request: Request):
    username = request.session.get("user")
    if not username:
        request.session["error_message"] = "Please login to access that page"
        return RedirectResponse("/", status_code=302)

    conn = get_connection()
    with conn.cursor() as cursor:
        cursor.execute("SELECT order_no, amount, phone_number, dateutc FROM order_history ORDER BY dateutc DESC")
        history = cursor.fetchall()
    conn.close()

    return templates.TemplateResponse("history.html", {
        "request": request,
        "username": username,
        "history": history
    })

# Logout
@fax.get("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/", status_code=302)
