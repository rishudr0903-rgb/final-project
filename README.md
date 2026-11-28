# BALAJI TRADING COMPANY — Product Catalog & Admin Portal

A Python (Flask + SQLite) catalog website for **BALAJI TRADING COMPANY**.

## Features
- **No Login Required for Customers**: Buyers can browse products, filter by category, search items, view item details, and click **Ask Price on WhatsApp** (or build a multi-item WhatsApp inquiry list) directly to your configured WhatsApp number.
- **Price Privacy by Default**: Product MRP and Discount prices are stored safely in the Admin Portal while buyers are prompted to ask for pricing directly via WhatsApp (with an optional Admin Setting to display MRP & Discount prices publicly if desired).
- **Admin Dashboard (`/admin/login`)**:
  - Upload product images (`PNG`, `JPG`, `JPEG`, `WEBP`, `GIF` up to 5 MB)
  - Manage **MRP Price**, **Discount Price**, calculated savings %, SKU, category, unit, stock status, and visibility
  - Update **WhatsApp number**, company details, and toggle public price visibility
  - Change admin username and password

## Quick Start

1. Run the application:
   ```powershell
   python app.py
   ```
2. Open in your browser:
   - Customer Website: `http://127.0.0.1:5000`
   - Admin Panel: `http://127.0.0.1:5000/admin/login`

## Default Admin Login
- **Username**: `admin`
- **Password**: `admin123`

> **Important**: After logging in, visit **Admin -> Settings** to set your real **WhatsApp Number** (with country code, e.g., `919876543210`) and change the default admin password.

## Deploying on Vercel
This project includes `vercel.json` and `api/index.py` for zero-config deployment on Vercel:
1. Push this repository to GitHub/GitLab/Bitbucket and import it in [Vercel](https://vercel.com).
2. (Recommended) Add an environment variable `SECRET_KEY` in Vercel Project Settings -> Environment Variables so admin sessions stay valid across deployments.
3. Deploy — Vercel will route all traffic through `api/index.py` and serve both the mobile-friendly catalog and admin portal over HTTPS.

> **Serverless Storage Note**: Vercel's filesystem is read-only outside `/tmp`. On Vercel, the bundled `data/balaji.db` and `static/uploads/` are copied/served automatically, while any new edits or image uploads in `/admin` are stored in `/tmp` (ephemeral across cold starts). For permanent cloud edits directly from `/admin`, connect an external database (e.g., Turso/Neon) and object storage (e.g., Vercel Blob).
