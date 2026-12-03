
from django.http import JsonResponse, HttpResponse
from django.shortcuts import render
from django.templatetags.static import static


APP_NAME = "Rescue Jah"


def manifest(request):
    """PWA application manifest."""

    data = {
        "name": APP_NAME,
        "short_name": APP_NAME,
        "description": "Rescue Jah Savings Platform",
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "orientation": "portrait",
        "background_color": "#ffffff",
        "theme_color": "#123456",
        "icons": [
            {
                "src": static("images/icon-192.png"),
                "sizes": "192x192",
                "type": "image/png",
                "purpose": "any"
            },
            {
                "src": static("images/icon-512.png"),
                "sizes": "512x512",
                "type": "image/png",
                "purpose": "any"
            }
        ]
    }

    response = JsonResponse(data)
    response["Cache-Control"] = "public, max-age=3600"
    return response


def service_worker(request):
    """Progressive Web App service worker."""

    javascript = """
const CACHE_NAME = "rescue-jah-v1";

self.addEventListener("install", event => {
    event.waitUntil(
        caches.open(CACHE_NAME)
    );
    self.skipWaiting();
});

self.addEventListener("activate", event => {
    event.waitUntil(
        (async () => {
            const keys = await caches.keys();

            await Promise.all(
                keys
                    .filter(key => key !== CACHE_NAME)
                    .map(key => caches.delete(key))
            );

            await self.clients.claim();
        })()
    );
});

self.addEventListener("fetch", event => {
    const request = event.request;

    if (request.method !== "GET") {
        return;
    }

    const url = new URL(request.url);

    // Cache only same-origin static files.
    if (
        url.origin === self.location.origin &&
        url.pathname.startsWith("/static/")
    ) {
        event.respondWith(
            (async () => {
                const cache = await caches.open(CACHE_NAME);
                const cached = await cache.match(request);

                if (cached) {
                    return cached;
                }

                try {
                    const response = await fetch(request);

                    if (response.ok) {
                        await cache.put(request, response.clone());
                    }

                    return response;
                } catch (error) {
                    return new Response(
                        "You are offline. Please reconnect.",
                        {
                            status: 503,
                            headers: {
                                "Content-Type": "text/plain"
                            }
                        }
                    );
                }
            })()
        );
    }
});
"""

    response = HttpResponse(
        javascript,
        content_type="application/javascript"
    )

    response["Service-Worker-Allowed"] = "/"
    response["Cache-Control"] = "no-cache"

    return response


def offline(request):
    """Render the offline fallback page."""

    return render(request, "savings/offline.html")
