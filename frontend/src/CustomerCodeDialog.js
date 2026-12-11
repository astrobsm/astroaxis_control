import React, { useEffect, useState } from 'react';
import { authedFetch } from './utils/api';
import { color, radius, space } from './ui/theme';
import { Banner, Btn } from './ui/kit';

/**
 * The customer's delivery code, shown to the two people entitled to it.
 *
 * WHO SEES THIS: the admin, and the sales person who created the order.
 * Nobody else, and the server is what enforces that — this dialog only
 * renders what it is given. A delivery person who could read the code
 * could mark an order delivered from the car park, which is the one thing
 * the whole chain of custody is built to prevent.
 *
 * It shows the SAME code every time. Reissuing would mint a new one and
 * silently kill whatever is already in the customer's phone, so resending
 * and reissuing are deliberately different actions.
 */
export default function CustomerCodeDialog({ orderId, orderNumber, onClose }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    let gone = false;
    (async () => {
      try {
        const res = await authedFetch(`/api/fulfilment/order/${orderId}/code`);
        const body = await res.json().catch(() => ({}));
        if (gone) return;
        if (!res.ok) throw new Error(body.detail || 'Could not read the code.');
        setData(body);
      } catch (e) { if (!gone) setError(e.message); }
    })();
    return () => { gone = true; };
  }, [orderId]);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(data.message);
      setCopied(true);
      setTimeout(() => setCopied(false), 2200);
    } catch (e) { setError('Could not copy — read the code out instead.'); }
  };

  return (
    <div className="modal-overlay" onClick={onClose}>
      <div className="modal" style={{ maxWidth: 480, width: '94%' }}
           onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <h3 style={{ margin: 0 }}>
            Customer code — {orderNumber || data?.order_number || ''}
          </h3>
          <Btn size="sm" variant="secondary" onClick={onClose}>Close</Btn>
        </div>
        <div className="modal-body">
          {error && <Banner tone="danger" title="Not shown">{error}</Banner>}
          {!data && !error && (
            <div style={{ padding: 18, color: color.textSecondary }}>
              Reading the code…
            </div>
          )}

          {data && (
            <>
              <div style={{ fontSize: 13, color: color.textSecondary,
                            marginBottom: space(1) }}>
                For <strong style={{ color: color.text }}>{data.customer}</strong>
              </div>

              {data.used && (
                <Banner tone="success" title="Already used">
                  This code was used to confirm delivery
                  {data.used_at ? ` on ${new Date(data.used_at).toLocaleString()}`
                    : ''}.
                </Banner>
              )}

              <div style={{ textAlign: 'center', background: color.royalBg,
                            borderRadius: radius.md, padding: '16px 12px',
                            margin: `${space(1.5)} 0` }}>
                <div style={{ fontSize: 11.5, color: color.textSecondary,
                              letterSpacing: 0.5 }}>
                  THE CUSTOMER&rsquo;S FOUR DIGITS
                </div>
                <div style={{ fontSize: 40, fontWeight: 800, letterSpacing: 12,
                              color: color.navy, marginTop: 4,
                              fontVariantNumeric: 'tabular-nums' }}>
                  {data.pin}
                </div>
              </div>

              <div style={{ fontSize: 12, color: color.textSecondary,
                            wordBreak: 'break-all', marginBottom: space(1.5) }}>
                {data.link}
              </div>

              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                {data.whatsapp_url && (
                  <Btn onClick={() => window.open(data.whatsapp_url, '_blank',
                                                  'noopener')}>
                    Send on WhatsApp
                  </Btn>
                )}
                <Btn variant="secondary" onClick={copy}>
                  {copied ? 'Copied' : 'Copy the message'}
                </Btn>
              </div>

              <div style={{ marginTop: space(2), fontSize: 12,
                            color: color.textMuted, lineHeight: 1.6 }}>
                This is the same code the customer already has — sending it
                again does not change it. Only you and an administrator can
                see it; the person delivering the goods cannot.
                {typeof data.times_viewed === 'number' && (
                  <> Looked at {data.times_viewed} time
                    {data.times_viewed === 1 ? '' : 's'}, and every look is
                    recorded.</>
                )}
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
