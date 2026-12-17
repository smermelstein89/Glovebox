"""Make realistic-looking receipt photos (and a PDF) to test the scanner with. Made-up shops and numbers."""
import sys, random
from pathlib import Path
import numpy as np, cv2
from PIL import Image, ImageDraw, ImageFont

OUT = Path(sys.argv[1])
MONO = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
SANS_B = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
rnd = random.Random(3)

def paper(lines, width_chars, font_px, title_px=None):
    f = ImageFont.truetype(MONO, font_px); fb = ImageFont.truetype(SANS_B, title_px or int(font_px * 1.6))
    cw = f.getbbox("M")[2]; lh = int(font_px * 1.45)
    W = cw * width_chars + 120; H = lh * len(lines) + 200
    img = Image.new("L", (W, H), 246); d = ImageDraw.Draw(img); y = 80
    for l in lines:
        if l.startswith("#"):
            t = l[1:]; d.text(((W - d.textlength(t, font=fb)) / 2, y), t, font=fb, fill=25); y += int(lh * 1.5)
        else:
            d.text((60, y), l, font=f, fill=30); y += lh
    return img

def photograph(img, out, angle=2.0, side=4032, blur=1.2, persp=0.03, rotate90=False):
    a = np.array(img)
    h, w = a.shape
    bg = np.full((int(h * 1.25), int(w * 1.3)), 120, np.uint8)
    y0, x0 = (bg.shape[0] - h) // 2, (bg.shape[1] - w) // 2
    bg[y0:y0 + h, x0:x0 + w] = a
    H, W = bg.shape
    src = np.float32([[x0, y0], [x0 + w, y0], [x0 + w, y0 + h], [x0, y0 + h]])
    j = lambda: rnd.uniform(-persp, persp) * w
    dst = np.float32([[x0 + j(), y0 + j()], [x0 + w + j(), y0 + j()], [x0 + w + j(), y0 + h + j()], [x0 + j(), y0 + h + j()]])
    M = cv2.getPerspectiveTransform(src, dst)
    bg = cv2.warpPerspective(bg, M, (W, H), borderValue=120)
    R = cv2.getRotationMatrix2D((W / 2, H / 2), angle, 1.0)
    bg = cv2.warpAffine(bg, R, (W, H), borderValue=120)
    shade = np.tile(np.linspace(0.82, 1.0, W, dtype=np.float32), (H, 1))  # light falls off to one side
    bg = np.clip(bg.astype(np.float32) * shade + np.random.default_rng(1).normal(0, 6, bg.shape), 0, 255).astype(np.uint8)
    bg = cv2.GaussianBlur(bg, (0, 0), blur)
    k = side / max(bg.shape)
    bg = cv2.resize(bg, (int(bg.shape[1] * k), int(bg.shape[0] * k)), interpolation=cv2.INTER_AREA)
    color = cv2.cvtColor(bg, cv2.COLOR_GRAY2BGR)
    color[:, :, 0] = np.clip(color[:, :, 0] * 0.93, 0, 255)  # warm indoor light
    if rotate90:
        color = cv2.rotate(color, cv2.ROTATE_90_COUNTERCLOCKWISE)
    cv2.imwrite(str(out), color, [cv2.IMWRITE_JPEG_QUALITY, 88])

shop = [
 "#VALLEY AUTO CARE",
 "        1234 Main St, Springfield NJ 07081",
 "        (973) 555-0142   valleyautocare.example",
 "",
 "INVOICE #48213                  Date: 11/20/2026",
 "Customer: S. Mermelstein",
 "Vehicle: 2019 Honda CR-V EX",
 "VIN: 2HKRW2H81KH612340",
 "Mileage In: 42,950          Mileage Out: 42,951",
 "",
 "DESCRIPTION                   QTY   PRICE  AMOUNT",
 "Synthetic oil change 0W-20      1   69.95   69.95",
 "Oil filter                      1    8.50    8.50",
 "Tire rotation                   1   25.00   25.00",
 "Cabin air filter                1   42.00   42.00",
 "Labor                                       30.00",
 "Shop supplies                                4.95",
 "",
 "                           Subtotal        180.40",
 "                           Sales Tax 6.625% 11.95",
 "                           TOTAL           192.35",
 "VISA ************1234                     192.35",
 "",
 "Thank you for your business!",
]
lube = [
 "#QUICK LUBE EXPRESS",
 " Store #212  Rt 22 Union NJ",
 " 908-555-0199",
 "",
 " 12/02/2026  09:41 AM",
 " Odometer: 18,204",
 "",
 " Full Synthetic Oil Service   79.99",
 " Wiper Blades (pair)          32.98",
 " Engine Air Filter            29.99",
 " Coupon SAVE10               -10.00",
 "",
 " SUBTOTAL                    132.96",
 " TAX                           8.81",
 " TOTAL                       141.77",
 "",
 " MASTERCARD                  141.77",
 " Next service: 23,204 mi or 06/02/2027",
]
gas = [
 "#SHELL",
 " 455 Morris Ave",
 " Summit NJ 07901",
 "",
 " 12/09/2026      07:12",
 " PUMP # 6",
 " REGULAR",
 " 12.437 GAL @ $3.199/GAL",
 " FUEL SALE              $39.79",
 " TOTAL                  $39.79",
 " DEBIT                  $39.79",
]
photograph(paper(shop, 50, 34), OUT / "shop_invoice.jpg", angle=1.8)
photograph(paper(lube, 32, 30), OUT / "quick_lube.jpg", angle=-2.5, blur=1.4)
photograph(paper(gas, 32, 28), OUT / "gas.jpg", angle=1.0, rotate90=True)

# A text PDF, as a shop might email it.
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas
c = canvas.Canvas(str(OUT / "dealer_invoice.pdf"), pagesize=letter)
c.setFont("Helvetica-Bold", 16); c.drawString(72, 720, "Summit Honda Service")
c.setFont("Helvetica", 10)
rows = ["Repair Order 77120        RO Date: 10/14/2026", "VIN 2HKRW2H81KH612340   Odometer In 41,880",
        "", "Brake pads front - replace                 189.00", "Brake rotors front (2)                     148.00",
        "Brake fluid flush                           99.00", "", "Subtotal                                   436.00",
        "Tax                                         28.89", "Total Due                                  464.89"]
y = 690
for r in rows:
    c.drawString(72, y, r); y -= 16
c.save()
print("made", sorted(p.name for p in OUT.iterdir()))
