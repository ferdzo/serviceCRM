from pathlib import Path
from urllib.parse import unquote

from django.conf import settings
from django.http import FileResponse, Http404, HttpResponseForbidden
from django.utils.deprecation import MiddlewareMixin


class MediaFileMiddleware(MiddlewareMixin):
    """
    Middleware to serve authenticated media files in small deployments.
    For high traffic sites, use nginx or Apache to serve media files.
    """

    def process_request(self, request):
        # Only handle media requests
        if not request.path.startswith(settings.MEDIA_URL):
            return None

        # Require authentication for private ticket attachments
        user = getattr(request, 'user', None)
        if not user or not user.is_authenticated:
            return HttpResponseForbidden("Authentication required")

        # Extract and normalize relative media path
        media_path = unquote(request.path[len(settings.MEDIA_URL):])
        if not media_path or media_path.endswith('/') or '\x00' in media_path:
            raise Http404("File not found")

        real_media_root = Path(settings.MEDIA_ROOT).resolve()
        candidate_path = (real_media_root / media_path).resolve()

        # Security check - ensure resolved path is strictly inside MEDIA_ROOT
        if not candidate_path.is_relative_to(real_media_root) or candidate_path == real_media_root:
            raise Http404("Access denied")

        if not candidate_path.exists() or not candidate_path.is_file():
            raise Http404("File not found")

        try:
            return FileResponse(open(candidate_path, 'rb'))
        except OSError:
            raise Http404("File not accessible")
