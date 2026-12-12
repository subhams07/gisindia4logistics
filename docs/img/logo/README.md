# Logo

| File | Use |
|---|---|
| `logo-source.webp` | The original artwork (917 × 1252, transparent background) |
| `logo.png` | Trimmed, 640 px tall: README, documents, slides |
| `icon-512.png`, `icon-192.png`, `icon-64.png` | Square icons cut to the head and horns, for avatars and app icons |
| `favicon.ico` | 16, 32, 48 and 64 px; a copy in `server/static/` is what the API serves at `/favicon.ico` |

Colours: dark green `#1C4334`, cream `#F2DBBC`, terracotta `#B6572C` (ears; the shoulder spot is `#C96336`).

To regenerate the PNG and icon files from a new source image, crop the transparent margin, scale `logo.png` to 640 px
tall, and cut the square icons from the top square of the trimmed image (the head and horns), with a 4 % margin.
