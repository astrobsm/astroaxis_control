import React, { useCallback, useEffect, useState } from 'react';
import { Btn, Card, Chip } from './ui/kit';
import { color, radius, space } from './ui/theme';
import { authedFetch, openAuthed } from './utils/api';
import PhotoCapture from './PhotoCapture';

/**
 * One person's own photograph and ID card.
 *
 * This app has no profile page, so this sits at the top of Settings, which
 * is the one screen everybody signed in can open. It renders nothing at all
 * for a login that is not tied to a staff record: there would be nowhere to
 * keep a photograph and nobody to card, and an empty panel asking for a
 * picture would be a request we could not honour.
 */
export default function MyPhotoAndCard({ currentUser }) {
  const [state, setState] = useState(null);
  const [photoUrl, setPhotoUrl] = useState(null);
  const [editing, setEditing] = useState(false);
  const [error, setError] = useState('');

  const load = useCallback(async () => {
    try {
      const res = await authedFetch('/api/idcards/me');
      if (!res.ok) return;
      setState(await res.json());
    } catch {
      /* Settings must still open if this one panel cannot load. */
    }
  }, []);

  useEffect(() => { load(); }, [load]);

  useEffect(() => {
    if (!state || !state.linked || state.needs_photo) { setPhotoUrl(null); return undefined; }
    let dead = false;
    let url = null;
    authedFetch('/api/idcards/me/photo')
      .then((r) => (r.ok ? r.blob() : null))
      .then((b) => { if (b && !dead) { url = URL.createObjectURL(b); setPhotoUrl(url); } })
      .catch(() => {});
    return () => { dead = true; if (url) URL.revokeObjectURL(url); };
  }, [state]);

  if (!state || !state.linked) return null;

  const save = async (payload) => {
    const res = await authedFetch('/api/idcards/me/photo', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (!res.ok) {
      const b = await res.json().catch(() => ({}));
      throw new Error(b.detail || 'The photo could not be saved.');
    }
    setEditing(false);
    await load();
  };

  return (
    <Card style={{ marginBottom: space(3) }}>
      <div style={{ display: 'flex', gap: space(3), flexWrap: 'wrap', alignItems: 'flex-start' }}>
        <div>
          <div style={{ fontWeight: 700, fontSize: 15, marginBottom: space(1) }}>
            Your photo and ID card
          </div>
          {editing || state.needs_photo ? (
            <PhotoCapture
              onSave={save}
              onSkip={editing ? () => setEditing(false) : undefined}
              skipLabel="Cancel"
              existingUrl={photoUrl}
            />
          ) : (
            <div style={{ display: 'flex', gap: space(2), alignItems: 'flex-start' }}>
              <div style={{
                width: 90, height: 120, borderRadius: radius.md, overflow: 'hidden',
                border: `1px solid ${color.borderStrong}`, background: color.bg,
              }}>
                {photoUrl && <img src={photoUrl} alt="" style={{ width: '100%', height: '100%', objectFit: 'cover' }} />}
              </div>
              <div>
                <div style={{ fontSize: 14, fontWeight: 600 }}>{currentUser && currentUser.full_name}</div>
                {state.card ? (
                  <>
                    <div style={{ marginTop: 6 }}>
                      <Chip tone="success">{state.card.staff_no}</Chip>
                    </div>
                    <div style={{ fontSize: 12.5, color: color.textSecondary, marginTop: 6 }}>
                      {state.card.band_label} &middot; valid until {state.card.expires_on}
                    </div>
                  </>
                ) : (
                  <div style={{ fontSize: 12.5, color: color.textMuted, marginTop: 6, maxWidth: 320 }}>
                    No ID card has been issued to you yet. Only an administrator
                    can issue one, and they cannot until your photograph is on file.
                  </div>
                )}
                <div style={{ display: 'flex', gap: space(1), marginTop: space(1.5), flexWrap: 'wrap' }}>
                  <Btn size="sm" variant="secondary" onClick={() => setEditing(true)}>Change photo</Btn>
                  {state.card && (
                    <Btn size="sm" onClick={() => openAuthed('/api/idcards/me/card.pdf')
                      .catch((e) => setError(e.message))}>
                      Download my card
                    </Btn>
                  )}
                </div>
                {error && <div style={{ color: color.danger, fontSize: 12.5, marginTop: 8 }}>{error}</div>}
              </div>
            </div>
          )}
        </div>
      </div>
    </Card>
  );
}
