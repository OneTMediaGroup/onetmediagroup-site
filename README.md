# One T Media Group website

Static GitHub Pages website for [onetmediagroup.ca](https://onetmediagroup.ca/), focused on One T Media Group's industrial software and mobile apps.

## Primary pages

- `index.html` — Company home page
- `one-t-industrial.html` — Industrial software overview
- `floor-flow.html` — Floor Flow product page
- `factory-on-call.html` — Factory On Call product page
- `apps.html` — Mobile app overview
- `grid-wars.html` — Grid Wars product page
- `guru-crew.html` — Guru Crew product page
- `contact.html` — Contact page

Additional product support, privacy, onboarding, and application files are kept alongside their related products.

## Local preview

Serve the repository root with any static web server. There is no build step.

## Deployment

The site is published with GitHub Pages from the repository root. Keep `CNAME`, `robots.txt`, and `sitemap.xml` in the root directory.

## PanelFlow test system

The existing [test link](https://onetmediagroup.ca/panel-car-playground/) opens the [PanelFlow v145 shared demo](https://panelflow-test-production.up.railway.app/) on Railway. The previous v100 app is replaced by a redirect at that address.

Railway builds `_panelflow_server/` from this repository; GitHub Pages excludes that underscore directory. The Python app uses a persistent volume for its fictional demo database. Hosting settings and upgrade notes are in `_panelflow_server/HOSTING.md`. The rest of the website continues to use GitHub Pages.
