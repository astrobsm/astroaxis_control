import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Btn } from './ui/kit';
import { color, radius, space } from './ui/theme';

/**
 * Take a headshot and shrink it before it ever leaves the phone.
 *
 * WHY THE WORK HAPPENS HERE
 * -------------------------
 * A photograph straight off a phone camera is three to six megabytes. On
 * the connection a driver has in Enugu that is a minute of waiting and
 * often a failed upload, and on the server it would need an imaging
 * library to make it printable. Cropping and re-encoding on the device
 * costs nothing, sends about 60 KB, and means the only format the backend
 * ever sees is the one reportlab can place directly.
 *
 * WHY 3:4 AND WHY CENTRED
 * -----------------------
 * The card has a 3:4 frame. Cropping to it here means what the person sees
 * in the preview is what prints -- no surprise haircut at the laminator.
 * The crop is taken from the centre because that is where a person puts
 * their face when a camera is pointed at them.
 */

const TARGET_H = 600;          // px tall, the card frame at ~560 dpi
const TARGET_W = 450;          // 3:4
const THUMB_H = 200;
const BUDGET = 80 * 1024;      // what we aim to send
const THUMB_BUDGET = 24 * 1024;

function cropTo34(img, outH, budget) {
  const outW = Math.round((outH * 3) / 4);
  const srcAspect = img.width / img.height;
  let sx = 0;
  let sy = 0;
  let sw = img.width;
  let sh = img.height;
  if (srcAspect > 3 / 4) {
    // Too wide: take a full-height column from the middle.
    sw = Math.round(img.height * (3 / 4));
    sx = Math.round((img.width - sw) / 2);
  } else {
    // Too tall: take a full-width band, biased slightly up, because a
    // dead-centre crop of a standing person cuts the forehead off.
    sh = Math.round(img.width * (4 / 3));
    sy = Math.round((img.height - sh) * 0.35);
  }
  const canvas = document.createElement('canvas');
  canvas.width = outW;
  canvas.height = outH;
  const ctx = canvas.getContext('2d');
  ctx.fillStyle = '#ffffff';
  ctx.fillRect(0, 0, outW, outH);
  ctx.imageSmoothingQuality = 'high';
  ctx.drawImage(img, sx, sy, sw, sh, 0, 0, outW, outH);

  // Step the quality down until it fits. Stopping at 0.45 rather than
  // chasing the budget to the floor: below that a face goes blotchy, and a
  // blotchy face on an ID card defeats the card.
  let quality = 0.86;
  let url = canvas.toDataURL('image/jpeg', quality);
  while (url.length * 0.75 > budget && quality > 0.45) {
    quality -= 0.08;
    url = canvas.toDataURL('image/jpeg', quality);
  }
  return { url, width: outW, height: outH, bytes: Math.round(url.length * 0.75) };
}

function loadImage(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error('That file could not be read.'));
    reader.onload = () => {
      const img = new Image();
      img.onload = () => resolve(img);
      img.onerror = () => reject(new Error('That file is not an image we can use.'));
      img.src = reader.result;
    };
    reader.readAsDataURL(file);
  });
}

export default function PhotoCapture({
  title = 'Your photo (headshot)',
  onSave,
  onSkip,
  skipLabel = 'Not now',
  existingUrl,
  compact = false,
}) {
  const fileRef = useRef(null);
  const cameraRef = useRef(null);
  const [preview, setPreview] = useState(null);
  const [thumb, setThumb] = useState(null);
  const [meta, setMeta] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const handle = useCallback(async (file) => {
    if (!file) return;
    setError('');
    setBusy(true);
    try {
      const img = await loadImage(file);
      if (img.width < 200 || img.height < 260) {
        throw new Error('That picture is too small to print. Take a new one.');
      }
      const big = cropTo34(img, TARGET_H, BUDGET);
      const small = cropTo34(img, THUMB_H, THUMB_BUDGET);
      setPreview(big.url);
      setThumb(small.url);
      setMeta({ width: big.width, height: big.height, bytes: big.bytes });
    } catch (e) {
      setError(e.message || 'That photo could not be used.');
    } finally {
      setBusy(false);
    }
  }, []);

  const save = async () => {
    if (!preview) return;
    setBusy(true);
    setError('');
    try {
      await onSave({ image: preview, thumb, width: meta.width, height: meta.height });
      setPreview(null);
      setThumb(null);
    } catch (e) {
      setError(e.message || 'The photo could not be saved.');
    } finally {
      setBusy(false);
    }
  };

  const shown = preview || existingUrl;

  return (
    <div>
      {!compact && (
        <div style={{ fontWeight: 700, fontSize: 15, marginBottom: space(1) }}>{title}</div>
      )}
      <div style={{ display: 'flex', gap: space(2), alignItems: 'flex-start' }}>
        <div style={{
          width: 108, height: 144, flex: '0 0 auto', borderRadius: radius.md,
          border: `1px solid ${color.borderStrong}`, background: color.bg,
          overflow: 'hidden', display: 'flex', alignItems: 'center',
          justifyContent: 'center', color: color.textMuted, fontSize: 12,
        }}>
          {shown
            ? <img src={shown} alt="Headshot preview" style={{ width: '100%', height: '100%', objectFit: 'cover' }} />
            : 'No photo'}
        </div>
        <div style={{ flex: 1, minWidth: 0 }}>
          {!compact && (
            <ul style={{
              margin: 0, paddingLeft: 18, color: color.textSecondary,
              fontSize: 12.5, lineHeight: 1.65,
            }}>
              <li>Face the camera, eyes open.</li>
              <li>Plain wall behind you.</li>
              <li>No cap, no sunglasses.</li>
              <li>Shoulders up, nothing covering your face.</li>
            </ul>
          )}
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: space(1), marginTop: space(1.5) }}>
            <Btn size="sm" onClick={() => cameraRef.current && cameraRef.current.click()} disabled={busy}>
              Take photo
            </Btn>
            <Btn size="sm" variant="secondary" onClick={() => fileRef.current && fileRef.current.click()} disabled={busy}>
              Choose a file
            </Btn>
            {preview && (
              <Btn size="sm" variant="accent" onClick={save} disabled={busy}>
                {busy ? 'Saving...' : 'Save photo'}
              </Btn>
            )}
            {onSkip && !preview && (
              <Btn size="sm" variant="ghost" onClick={onSkip} disabled={busy}>{skipLabel}</Btn>
            )}
          </div>
          {meta && (
            <div style={{ marginTop: space(1), fontSize: 11.5, color: color.textMuted }}>
              Cropped to {meta.width}&times;{meta.height}, about {Math.round(meta.bytes / 1024)} KB.
            </div>
          )}
          {error && (
            <div style={{ marginTop: space(1), fontSize: 12.5, color: color.danger }}>{error}</div>
          )}
        </div>
      </div>
      {/* capture="user" asks for the front camera; a laptop ignores it and
          opens the file picker, which is the right fallback. */}
      <input ref={cameraRef} type="file" accept="image/*" capture="user"
        style={{ display: 'none' }}
        onChange={(e) => handle(e.target.files && e.target.files[0])} />
      <input ref={fileRef} type="file" accept="image/jpeg,image/png,image/webp"
        style={{ display: 'none' }}
        onChange={(e) => handle(e.target.files && e.target.files[0])} />
    </div>
  );
}

/** The prompt shown once a session to somebody who has no photo yet. */
export function PhotoPrompt({ onSave, onSkip }) {
  const [closing, setClosing] = useState(false);
  useEffect(() => { setClosing(false); }, []);
  if (closing) return null;
  return (
    <div style={{
      position: 'fixed', inset: 0, zIndex: 4000, background: 'rgba(15,23,42,0.55)',
      display: 'flex', alignItems: 'center', justifyContent: 'center', padding: space(2),
    }}>
      <div style={{
        background: '#fff', borderRadius: radius.lg, padding: space(3),
        maxWidth: 520, width: '100%', boxShadow: '0 24px 60px rgba(0,0,0,0.3)',
      }}>
        <div style={{ fontWeight: 700, fontSize: 17, marginBottom: space(0.5) }}>
          We need a photograph of you
        </div>
        <div style={{ color: color.textSecondary, fontSize: 13.5, marginBottom: space(2) }}>
          It goes on your staff ID card and beside your name in the app. It
          takes about ten seconds, and you can do it later if now is a bad
          moment.
        </div>
        <PhotoCapture
          onSave={async (payload) => { await onSave(payload); setClosing(true); }}
          onSkip={() => { setClosing(true); onSkip && onSkip(); }}
        />
      </div>
    </div>
  );
}
