# VivaVoce AI: frontend (Akshara)

Needs Node 20.19 or newer (tested on Node 22).

```
npm install
npm run dev      # open http://localhost:3000
npm test
npm run build
```

## Mock mode and real backend

With no settings the app runs on **sample data** and says so on screen.
To use the FastAPI backend, copy `.env.example` to `.env.local`, set
`NEXT_PUBLIC_API_BASE_URL=http://localhost:8000`, and restart `npm run dev`.

## Trying the screens in mock mode

| Enter | You see |
|---|---|
| `https://github.com/octo/demo` | full journey |
| a short first answer (under 25 words) | the follow-up |
| `.../octo/private` | private or missing repository error |
| `.../octo/slow` | timeout error |
| `.../octo/broken` | server error |
| `.../octo/unsupported` | unsupported language notice |

## 3D home page

Desktop shows a three.js scene. Screens under 861 px, no WebGL, data saver, two or fewer CPU cores
and "reduce motion" get a static card, and three.js is not downloaded. If the frame rate drops,
the scene lowers its resolution, then switches to the card. There is also an on/off button.
Add `?3d=on` to the address to force it on.

## Limits

- Refreshing the page ends the session.
- Voice input depends on the browser; typing always works.
- The real backend has not been connected or tested yet. See `API_ASSUMPTIONS.md`.
