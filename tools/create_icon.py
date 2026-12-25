"""Create the desktop shortcut's small photo-themed icon."""

from pathlib import Path

from PIL import Image, ImageDraw

icon = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
draw = ImageDraw.Draw(icon)
draw.rounded_rectangle((12, 12, 244, 244), radius=48, fill="#2757c5")
draw.rounded_rectangle((42, 58, 214, 198), radius=15, fill="#ffffff")
draw.rectangle((54, 70, 202, 186), fill="#c7e9ff")
draw.ellipse((151, 83, 179, 111), fill="#ffca4e")
draw.polygon([(54, 177), (102, 120), (132, 151), (151, 133), (202, 184), (54, 184)], fill="#288b70")
destination = Path(__file__).resolve().parent.parent / "photo_organizer.ico"
icon.save(destination, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
