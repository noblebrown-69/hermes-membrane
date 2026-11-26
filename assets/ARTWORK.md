# Artwork

| File | Size | Ratio | Used by |
|---|---|---|---|
| `banner.png` | 1200 × 600 px | 2:1 | README header, dashboard hero (`GET /api/plugins/membrane/banner`), catalog `image:` |
| `screenshot-dashboard.png` | 1280 × 720 px | 16:9 | README Dashboard section, catalog `screenshots:` |
| `architecture.png` | 1200 × 600 px | 2:1 | README diagram (rendered from `architecture.svg`) |
| `architecture.svg` | vector | 2:1 | editable source of the diagram |

The dashboard screenshot is rendered from the real `dashboard/dist/index.js`
and `style.css` with sample data (no real profiles or memories).

Catalog URLs pin these files to the release commit, e.g.
`https://raw.githubusercontent.com/noblebrown-69/hermes-membrane/<sha>/assets/banner.png`.
