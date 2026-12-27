from __future__ import annotations
import base64
from collections.abc import Mapping
from dataclasses import dataclass
from hashlib import sha1
from io import BytesIO
from pathlib import Path
from typing import Any
from PIL import Image
from .errors import TemplateError

@dataclass
class MediaAsset:
    path: Path
    alt: str | None = None
    caption: str | None = None
    width: str | None = None

def _ensure_assets_dir(assets_dir: Path) -> None:
    assets_dir.mkdir(parents=True, exist_ok=True)

def _hash_bytes(raw: bytes) -> str:
    return sha1(raw).hexdigest()[:12]

def _detect_image_ext(raw: bytes, explicit_ext: str | None = None) -> str:
    if explicit_ext:
        cleaned = explicit_ext.lower().lstrip('.')
        if cleaned == 'jpeg':
            return 'jpg'
        if cleaned in {'png', 'jpg', 'gif', 'webp', 'svg'}:
            return cleaned
    if raw.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'png'
    if raw.startswith(b'\xff\xd8\xff'):
        return 'jpg'
    if raw.startswith((b'GIF87a', b'GIF89a')):
        return 'gif'
    if len(raw) >= 12 and raw[:4] == b'RIFF' and raw[8:12] == b'WEBP':
        return 'webp'
    head = raw[:512].lstrip()
    if head.startswith(b'<svg') or (head.startswith(b'<?xml') and b'<svg' in raw[:1024]):
        return 'svg'
    return 'png'

def save_image_bytes(raw: bytes, assets_dir: Path, *, ext: str | None = None) -> Path:
    _ensure_assets_dir(assets_dir)
    detected = _detect_image_ext(raw, ext)
    name = f'img_{_hash_bytes(raw)}.{detected}'
    out = assets_dir / name
    out.write_bytes(raw)
    return out

def save_pil_image(image: Image.Image, assets_dir: Path) -> Path:
    _ensure_assets_dir(assets_dir)
    buf = BytesIO()
    image.save(buf, format='PNG')
    raw = buf.getvalue()
    name = f'img_{_hash_bytes(raw)}.png'
    out = assets_dir / name
    out.write_bytes(raw)
    return out

def save_matplotlib_figure(figure: Any, assets_dir: Path) -> Path:
    _ensure_assets_dir(assets_dir)
    buf = BytesIO()
    figure.savefig(buf, format='png', bbox_inches='tight')
    raw = buf.getvalue()
    name = f'fig_{_hash_bytes(raw)}.png'
    out = assets_dir / name
    out.write_bytes(raw)
    return out

def _ext_from_media_type(media_type: str | None) -> str | None:
    if not media_type:
        return None
    mt = media_type.split(';')[0].strip().lower()
    return {
        'image/png': 'png',
        'image/jpeg': 'jpg',
        'image/gif': 'gif',
        'image/webp': 'webp',
        'image/svg+xml': 'svg',
    }.get(mt)

def resolve_media_value(value: Any, assets_dir: Path) -> MediaAsset | None:
    if isinstance(value, (str, Path)):
        return MediaAsset(Path(value))
    if isinstance(value, (bytes, bytearray)):
        return MediaAsset(save_image_bytes(bytes(value), assets_dir))
    if isinstance(value, Image.Image):
        return MediaAsset(save_pil_image(value, assets_dir))
    if value.__class__.__name__ == 'Figure' and value.__class__.__module__.startswith('matplotlib'):
        return MediaAsset(save_matplotlib_figure(value, assets_dir))
    if isinstance(value, Mapping):
        alt = str(value['alt']) if value.get('alt') is not None else None
        caption = str(value['caption']) if value.get('caption') is not None else None
        width = str(value['width']) if value.get('width') is not None else None
        ext = value.get('ext') or _ext_from_media_type(value.get('media_type'))
        if 'path' in value and value['path'] is not None:
            return MediaAsset(Path(value['path']), alt=alt, caption=caption, width=width)
        if 'bytes' in value and isinstance(value['bytes'], (bytes, bytearray)):
            return MediaAsset(save_image_bytes(bytes(value['bytes']), assets_dir, ext=ext), alt=alt, caption=caption, width=width)
        if 'svg' in value and isinstance(value['svg'], str):
            return MediaAsset(save_image_bytes(value['svg'].encode('utf-8'), assets_dir, ext='svg'), alt=alt, caption=caption, width=width)
        if 'base64' in value and isinstance(value['base64'], str):
            b64_text = value['base64'].strip()
            if ',' in b64_text and b64_text.startswith('data:'):
                header, b64_text = b64_text.split(',', 1)
                if not ext and ';base64' in header:
                    ext = _ext_from_media_type(header[5:].split(';')[0])
            try:
                raw = base64.b64decode(b64_text)
            except (ValueError, TypeError) as exc:
                raise TemplateError("MEDIA: invalid base64 payload in media descriptor.") from exc
            return MediaAsset(save_image_bytes(raw, assets_dir, ext=ext), alt=alt, caption=caption, width=width)
        if 'image' in value and isinstance(value['image'], Image.Image):
            return MediaAsset(save_pil_image(value['image'], assets_dir), alt=alt, caption=caption, width=width)
        if 'figure' in value:
            fig = value['figure']
            if fig.__class__.__name__ == 'Figure' and fig.__class__.__module__.startswith('matplotlib'):
                return MediaAsset(save_matplotlib_figure(fig, assets_dir), alt=alt, caption=caption, width=width)
    return None

def render_media_markup(asset: MediaAsset, mode: str, var_name: str) -> str:
    path_text = asset.path.as_posix()
    alt_text = asset.alt if asset.alt is not None else var_name
    if mode == 'html':
        width_attr = f' width="{asset.width}"' if asset.width else ''
        img = f'<img src="{path_text}" alt="{alt_text}"{width_attr} />'
        if asset.caption:
            return f'<figure>{img}<figcaption>{asset.caption}</figcaption></figure>'
        return img
    md = f'![{alt_text}]({path_text})'
    if asset.caption:
        return f'{md}\n*{asset.caption}*'
    return md
