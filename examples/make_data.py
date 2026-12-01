"""Generates the example tables (deterministic)."""

import csv
import random
from pathlib import Path

rng = random.Random(42)
here = Path(__file__).parent
regions = ["North", "South", "East", "West"]
cities = {"North": ["Delhi", "Chandigarh"], "South": ["Bengaluru", "Chennai"], "East": ["Kolkata"], "West": ["Mumbai", "Pune"]}
names = ["Aarav", "Diya", "Kabir", "Meera", "Vivaan", "Anaya", "Rohan", "Isha", "Arjun", "Sara", "Dev", "Nisha"]

with open(here / "customers.csv", "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["id", "name", "region", "city", "signup_year"])
    for i in range(1, 201):
        region = rng.choice(regions)
        w.writerow([i, f"{rng.choice(names)} {chr(65 + i % 26)}.", region, rng.choice(cities[region]), rng.randint(2019, 2025)])

products = [("Laptop", "Electronics", 55000), ("Phone", "Electronics", 25000), ("Headphones", "Electronics", 3000),
            ("Desk", "Furniture", 12000), ("Chair", "Furniture", 7000), ("Notebook", "Stationery", 120),
            ("Pen", "Stationery", 40), ("Backpack", "Accessories", 2500), ("Watch", "Accessories", 9000)]
with open(here / "products.csv", "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["id", "name", "category", "price"])
    for i, (n, c, p) in enumerate(products, 1):
        w.writerow([i, n, c, p])

with open(here / "orders.csv", "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["id", "customer_id", "product_id", "quantity", "discount", "status"])
    for i in range(1, 2001):
        cust = rng.randint(1, 210)  # a few orders point to customers that don't exist
        discount = "" if rng.random() < 0.3 else round(rng.choice([0.05, 0.1, 0.15, 0.2]), 2)
        w.writerow([i, cust, rng.randint(1, len(products)), rng.randint(1, 5), discount, rng.choice(["paid", "paid", "paid", "refunded", "pending"])])
