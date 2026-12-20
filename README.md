# Kanhaiya Eye Care & Optical - catalog website (Flask + SQLite)

A simple 4-page catalog site: **Home, Catalog, About, Contact** (plus a product detail page opened from each card).
Visitors browse eyewear by category, then call, WhatsApp or send an enquiry. The owner area is unchanged.

## Run
Windows: double-click `START_WINDOWS.bat`. Mac/Linux: `./start_mac_linux.sh`. Manual: `pip install -r requirements.txt`, `python app.py`.
Website http://127.0.0.1:5000 - Owner http://127.0.0.1:5000/owner/login (first login owner / owner123, change it at once).
**If you ran an earlier version, delete `shop.db` once** so the new shop details and categories load (it also clears old test data).

## Categories (Owner > Categories)
Customers browse two departments, **Lenses** and **Frames**, and can filter by any category under them.
Lenses: ZEISS Lenses, Prime Lenses, Crizal Lenses, Contact Lenses, Blue-Cut Lenses, Single Vision, Progressive & Bifocal, Photochromic, Digital / Freeform, Anti-Reflective, Polarized, High-Index, Aspheric, Computer / Office, Reading, Kids', UV-Protection.
Frames: Ray-Ban Frames, David Parker Frames, Red Grapes Frames, Baby Frames, Unbranded Frames, Sunglasses.
Every lens category starts with products (`seed_lens_products.json`, `seed_lens_fixes.json`, added once on first start, existing products are never changed). Their pictures in `static/photos/lenses/` are **illustrative drawings** (marked on the image), not manufacturer photos. Open a product in Owner > Products and upload your own photo to replace one.
Rename a category (for example to fix the spelling of "Red Grapes" or "Baby"), move it between departments, hide it from the
menu, add a new one, or remove an empty one. Products keep their category when it is renamed.
Products from the earlier version of the site that are not in these categories appear under "Other products" until you open
each product and choose a new category. Before the first start after this upgrade the app copies your database to
`shop.db.backup-before-categories-<date>`. A product in an earlier category whose Brand is exactly David Parker, Ray-Ban,
Zeiss, Crizal or Prime is moved to that brand's category once, during the upgrade.

## Add products (Owner > Products)
Name, category (grouped under Lenses and Frames), brand,
price, discounted price (shows a "% off" badge and strikes the old price), description and a photo. Empty price shows "Ask for price".

## Change shop details (Owner > Shop details)
Phones, WhatsApp number, address, opening hours, email, social links, About text, and an optional offer line shown above the
header on every page (leave it empty for none). Email, hours and social links are hidden until you fill them in.

## Photos
Real shop photos are in `static/photos/` (WebP, original proportions). Replace a file with the same name to change it.
`legacy/` holds the earlier homepage, banners and watch/clock files, kept for reference and not used by the site.

## Put it online
    export SECURE_COOKIES=1 SECRET_KEY=... OWNER_PASS=...
    pip install -r requirements-production.txt
    gunicorn -w 2 -b 0.0.0.0:8000 app:app
Use HTTPS. Back up `shop.db` and `static/uploads/` regularly.


See `CATALOG_REVIEW.md` for what was verified against manufacturer pages and what the shop should confirm.
