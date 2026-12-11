import React, { useEffect, useState } from 'react';
import { QRCodeSVG } from 'qrcode.react';

/**
 * The page the CUSTOMER opens from the link in their WhatsApp message.
 *
 * NO LOGIN. The person opening this has never signed in to anything and
 * never will. A login page here made the QR code unreachable, which left
 * the four digits in the same message as the only thing that ever worked.
 *
 * Nothing on this page is a secret the holder does not already have — the
 * PIN was in the same message as the link. All the page does is turn it
 * into something a delivery person can scan.
 */
export default function DeliveryCode({ token }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    let gone = false;
    (async () => {
      try {
        const res = await fetch(`/api/public/delivery/${encodeURIComponent(token)}`);
        const body = await res.json().catch(() => ({}));
        if (gone) return;
        if (!res.ok) throw new Error(body.detail || 'This link did not open.');
        setData(body);
      } catch (e) {
        if (!gone) setError(e.message);
      }
    })();
    return () => { gone = true; };
  }, [token]);

  // Deliberately self-contained styling: this page is opened on a phone,
  // often on a poor connection, by somebody who is standing at their door.
  const page = {
    minHeight: '100vh', background: '#f8fafc', margin: 0,
    fontFamily: 'system-ui, -apple-system, "Segoe UI", Roboto, sans-serif',
    display: 'flex', alignItems: 'flex-start', justifyContent: 'center',
    padding: '20px 14px 40px',
  };
  const card = {
    background: '#fff', borderRadius: 16, maxWidth: 420, width: '100%',
    boxShadow: '0 4px 24px rgba(15,23,42,0.10)', overflow: 'hidden',
  };
  const head = {
    background: '#1e3a8a', color: '#fff', padding: '18px 20px',
  };

  if (error) {
    return (
      <div style={page}><div style={card}>
        <div style={head}><strong>Bonnesante Medicals</strong></div>
        <div style={{ padding: 22 }}>
          <h2 style={{ margin: '0 0 8px', fontSize: 17, color: '#b91c1c' }}>
            This link did not open
          </h2>
          <p style={{ margin: 0, fontSize: 14, color: '#475569',
                      lineHeight: 1.55 }}>{error}</p>
        </div>
      </div></div>
    );
  }

  if (!data) {
    return (
      <div style={page}><div style={card}>
        <div style={head}><strong>Bonnesante Medicals</strong></div>
        <div style={{ padding: 30, textAlign: 'center', color: '#64748b' }}>
          Opening your delivery code…
        </div>
      </div></div>
    );
  }

  const spent = data.used || data.expired;

  return (
    <div style={page}>
      <div style={card}>
        <div style={head}>
          <div style={{ fontSize: 12, opacity: 0.85, letterSpacing: 0.4 }}>
            BONNESANTE MEDICALS
          </div>
          <div style={{ fontSize: 17, fontWeight: 700, marginTop: 2 }}>
            Your delivery code
          </div>
          <div style={{ fontSize: 12.5, opacity: 0.9, marginTop: 4 }}>
            Order {data.order_number}
          </div>
        </div>

        <div style={{ padding: '22px 20px 26px' }}>
          <p style={{ margin: '0 0 16px', fontSize: 14.5, color: '#334155' }}>
            Good day {data.customer},
          </p>

          {data.used && (
            <div style={{ background: '#ecfdf5', border: '1px solid #a7f3d0',
                          borderRadius: 10, padding: '12px 14px',
                          marginBottom: 16, fontSize: 13.5, color: '#065f46' }}>
              <strong>This order is already recorded as delivered.</strong>
              <div style={{ marginTop: 4 }}>
                If you have not received it, call us straight away.
              </div>
            </div>
          )}
          {data.expired && !data.used && (
            <div style={{ background: '#fffbeb', border: '1px solid #fde68a',
                          borderRadius: 10, padding: '12px 14px',
                          marginBottom: 16, fontSize: 13.5, color: '#92400e' }}>
              <strong>This code has expired.</strong>
              <div style={{ marginTop: 4 }}>
                Call us and we will send you a new one.
              </div>
            </div>
          )}

          {!spent && (
            <>
              <div style={{ textAlign: 'center', padding: '6px 0 2px' }}>
                {/* Encodes this same page's address: the delivery staff
                    scan it, which proves the customer was holding the
                    link when the goods arrived. */}
                <div style={{ display: 'inline-block', padding: 14,
                              background: '#fff', borderRadius: 14,
                              border: '1px solid #e2e8f0' }}>
                  <QRCodeSVG
                    value={typeof window !== 'undefined'
                      ? window.location.href : ''}
                    size={208}
                    level="M"
                    includeMargin={false}
                  />
                </div>
              </div>

              <p style={{ textAlign: 'center', fontSize: 13, color: '#64748b',
                          margin: '14px 0 6px' }}>
                Show this to our delivery staff
              </p>

              {/* Codes issued before the page existed cannot have their
                  four digits recovered — they were only ever hashed. The
                  customer still has them in the message this link came
                  from, so say that instead of showing four dashes. */}
              {data.pin ? (
                <div style={{ textAlign: 'center', margin: '14px 0 4px' }}>
                  <div style={{ fontSize: 12, color: '#64748b',
                                letterSpacing: 0.4 }}>
                    OR READ OUT THESE FOUR DIGITS
                  </div>
                  <div style={{ fontSize: 42, fontWeight: 800,
                                letterSpacing: 10, color: '#1e3a8a',
                                marginTop: 6,
                                fontVariantNumeric: 'tabular-nums' }}>
                    {data.pin}
                  </div>
                </div>
              ) : (
                <p style={{ textAlign: 'center', fontSize: 13,
                            color: '#64748b', margin: '14px 0 4px' }}>
                  Or read out the four digits in the message this link
                  came from.
                </p>
              )}
            </>
          )}

          <div style={{ background: '#fef2f2', border: '1px solid #fecaca',
                        borderRadius: 10, padding: '13px 15px', marginTop: 20,
                        fontSize: 13.5, color: '#991b1b', lineHeight: 1.55 }}>
            <strong>Do not give this code to anyone until the goods are in
            your hands.</strong> It is what confirms you received your order.
            Once it is used, the delivery is recorded as complete.
          </div>

          <p style={{ fontSize: 12.5, color: '#94a3b8', marginTop: 18,
                      marginBottom: 0, textAlign: 'center' }}>
            Thank you for your patronage.
          </p>
        </div>
      </div>
    </div>
  );
}
