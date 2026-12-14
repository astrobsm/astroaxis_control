import React, { useState, useEffect, Suspense } from 'react';
import Login from './Login';
import ErrorBoundary from './ui/ErrorBoundary';

// AppMain is the whole ERP in one module. Loading it lazily keeps it out of
// the entry chunk, which is what the public pages below actually need: a
// guard scanning a staff card, or a customer opening a delivery link, is on
// a phone with one bar and should not download the back office to read one
// screen. Everything after the auth gate waits on the same Suspense
// boundary, so a signed-in user sees it exactly once, at sign-in.
const AppMain = React.lazy(() => import('./AppMain'));
// Same reasoning, more so: the verify page is reached from a QR code by
// somebody who has never used this system.
const VerifyStaff = React.lazy(() => import('./VerifyStaff'));
// The three recruitment links, all lazy for the same reason as the two
// above: a candidate opening an advert from WhatsApp, or a new employee
// reading the handbook before they resume, has no account here and must not
// download the back office to fill in a form.
const ApplyPage = React.lazy(() => import('./ApplyPage'));
const CandidatePage = React.lazy(() => import('./CandidatePage'));
const OnboardPage = React.lazy(() => import('./OnboardPage'));
import Settings from './Settings';
import NotificationSettings from './NotificationSettings';
import WifiLogin from './WifiLogin';
import DistributorOrderPage from './DistributorOrderPage';
import DistributorRegistrationPage from './DistributorRegistrationPage';
import MeetingGuestPage from './MeetingGuestPage';
import FieldPortal from './FieldPortal';
import DeliveryCode from './DeliveryCode';
import SetTransactionPin from './SetTransactionPin';
import API_BASE_URL from './config';
import { isPushSupported, getNotificationPermission, subscribeToPush } from './utils/pushNotifications';
import './styles.css';
import { authedFetch } from './utils/api';

function App() {
  const [isAuthenticated, setIsAuthenticated] = useState(false);
  const [currentUser, setCurrentUser] = useState(null);
  // Deferring the PIN prompt lasts for THIS sign-in only. Somebody who
  // never sets one cannot release goods, and finding that out at the
  // loading bay is worse than being asked again tomorrow.
  const [pinDeferred, setPinDeferred] = useState(false);
  const [showSettings, setShowSettings] = useState(false);
  const [showNotificationSettings, setShowNotificationSettings] = useState(false);
  const [deferredPrompt, setDeferredPrompt] = useState(null);
  const [showInstallPrompt, setShowInstallPrompt] = useState(false);
  const [online, setOnline] = useState(navigator.onLine);
  const [commUnread, setCommUnread] = useState({ notices: 0, messages: {}, messages_total: 0 });
  const [commToast, setCommToast] = useState(null);

  useEffect(() => {
    const token = localStorage.getItem('access_token');
    const user = localStorage.getItem('user');
    if (token && user) {
      try {
        setCurrentUser(JSON.parse(user));
        setIsAuthenticated(true);
        
        // Auto-subscribe to push notifications if permission granted
        if (isPushSupported() && getNotificationPermission() === 'granted') {
          subscribeToPush().catch(err => console.log('Push subscription check:', err));
        }
      } catch (error) {
        console.error('Error parsing user data:', error);
        localStorage.clear();
      }
    }

    // PWA Install Prompt Handler
    const handleBeforeInstallPrompt = (e) => {
      e.preventDefault();
      setDeferredPrompt(e);
      setShowInstallPrompt(true);
    };

    // Online/offline handlers
    const handleOnline = () => setOnline(true);
    const handleOffline = () => setOnline(false);

    window.addEventListener('beforeinstallprompt', handleBeforeInstallPrompt);
    window.addEventListener('online', handleOnline);
    window.addEventListener('offline', handleOffline);

    // Detect if app is installed
    window.addEventListener('appinstalled', () => {
      console.log('✅ ASTRO-ASIX PWA installed successfully!');
      setShowInstallPrompt(false);
      setDeferredPrompt(null);
    });

    return () => {
      window.removeEventListener('beforeinstallprompt', handleBeforeInstallPrompt);
      window.removeEventListener('online', handleOnline);
      window.removeEventListener('offline', handleOffline);
    };
  }, []);

  // ========= GLOBAL COMMUNICATION NOTIFICATION POLLING =========
  useEffect(() => {
    if (!isAuthenticated) return;

    // Initialize last-seen timestamps from localStorage
    const getLastSeen = (key) => localStorage.getItem(key) || new Date(0).toISOString();

    const fetchUnread = async () => {
      if (document.visibilityState !== 'visible') return;
      try {
        const nSince = getLastSeen('comm_notices_last_seen');
        const mSince = getLastSeen('comm_messages_last_seen');
        const res = await authedFetch(`/api/communication/unread?notices_since=${encodeURIComponent(nSince)}&messages_since=${encodeURIComponent(mSince)}`);
        if (!res.ok) return;
        const data = await res.json();

        setCommUnread(prev => {
          // Show toast if counts increased
          const prevTotal = prev.notices + prev.messages_total;
          const newTotal = data.notices + data.messages_total;
          if (newTotal > prevTotal && prevTotal >= 0) {
            const diff = newTotal - prevTotal;
            if (data.notices > prev.notices) {
              setCommToast({ type: 'notice', text: `${data.notices - prev.notices} new notice${data.notices - prev.notices > 1 ? 's' : ''} posted`, time: Date.now() });
            } else if (data.messages_total > prev.messages_total) {
              // Find which channel got new messages
              const chanNames = Object.keys(data.messages);
              const newChan = chanNames.find(ch => (data.messages[ch] || 0) > (prev.messages[ch] || 0));
              setCommToast({ type: 'chat', text: `${data.messages_total - prev.messages_total} new message${diff > 1 ? 's' : ''} in ${newChan || 'chat'}`, time: Date.now() });
            }
            // Play notification sound
            try {
              const ctx = new (window.AudioContext || window.webkitAudioContext)();
              const osc = ctx.createOscillator();
              const gain = ctx.createGain();
              osc.connect(gain);
              gain.connect(ctx.destination);
              osc.type = 'sine';
              osc.frequency.setValueAtTime(880, ctx.currentTime);
              osc.frequency.setValueAtTime(1100, ctx.currentTime + 0.1);
              gain.gain.setValueAtTime(0.3, ctx.currentTime);
              gain.gain.exponentialRampToValueAtTime(0.01, ctx.currentTime + 0.3);
              osc.start(ctx.currentTime);
              osc.stop(ctx.currentTime + 0.3);
            } catch(e) {}
          }
          return data;
        });
      } catch(e) { /* ignore polling errors */ }
    };

    fetchUnread();
    const interval = setInterval(fetchUnread, 10000);
    return () => clearInterval(interval);
  }, [isAuthenticated]);

  // Auto-dismiss toast after 5 seconds
  useEffect(() => {
    if (!commToast) return;
    const t = setTimeout(() => setCommToast(null), 5000);
    return () => clearTimeout(t);
  }, [commToast]);

  // Helper: mark notices as seen (called from AppMain when user views Notice Board)
  const markNoticesSeen = () => {
    localStorage.setItem('comm_notices_last_seen', new Date().toISOString());
    setCommUnread(prev => ({ ...prev, notices: 0 }));
  };
  // Helper: mark messages as seen (called from AppMain when user views Team Chat)
  const markMessagesSeen = () => {
    localStorage.setItem('comm_messages_last_seen', new Date().toISOString());
    setCommUnread(prev => ({ ...prev, messages: {}, messages_total: 0 }));
  };

  const handleInstallClick = async () => {
    if (!deferredPrompt) return;
    
    deferredPrompt.prompt();
    const { outcome } = await deferredPrompt.userChoice;
    
    if (outcome === 'accepted') {
      console.log('✅ User accepted the install prompt');
    } else {
      console.log('❌ User dismissed the install prompt');
    }
    
    setDeferredPrompt(null);
    setShowInstallPrompt(false);
  };

  const handleLoginSuccess = (user) => {
    setCurrentUser(user);
    setIsAuthenticated(true);
  };
  const handleLogout = () => {
    const token = localStorage.getItem('access_token');
    if (token) {
      authedFetch(`${API_BASE_URL}/api/auth/logout`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ token }),
      }).catch(err => console.error('Logout error:', err));
    }
    localStorage.removeItem('access_token');
    localStorage.removeItem('user');
    setIsAuthenticated(false);
    setCurrentUser(null);
    setShowSettings(false);
  };

  // The customer's delivery code -- /d/<token>. Before the auth gate, and
  // this is the one that matters most: it goes to a customer standing at
  // their own door who has never signed in to anything. A login screen here
  // made the QR code unreachable, so the four digits in the same WhatsApp
  // message were the only part that ever worked.
  if (typeof window !== 'undefined'
      && window.location.pathname.startsWith('/d/')) {
    const deliveryToken = window.location.pathname.slice('/d/'.length);
    if (deliveryToken) return <DeliveryCode token={deliveryToken} />;
  }

  // Distributor ordering link — /order/<token>. Rendered before the auth gate
  // because the token in the URL IS the credential; a distributor has no
  // account here and must never be shown a login screen.
  if (typeof window !== 'undefined'
      && window.location.pathname.startsWith('/order/')) {
    const orderToken = window.location.pathname.slice('/order/'.length);
    if (orderToken) return <DistributorOrderPage token={orderToken} />;
  }

  // Distributor application form -- /register/<token>. Also before the gate,
  // and for the opposite reason: this link is meant to be forwarded, so the
  // people opening it have no account and never will until they are approved.
  if (typeof window !== 'undefined'
      && window.location.pathname.startsWith('/register/')) {
    const registerToken = window.location.pathname.slice('/register/'.length);
    if (registerToken) return <DistributorRegistrationPage token={registerToken} />;
  }

  // Joining a meeting -- /meet/<token>. Before the auth gate, like the two
  // above: the people opening it have no account, and the link admits them to
  // one meeting and to nothing else in the ERP.
  if (typeof window !== 'undefined'
      && window.location.pathname.startsWith('/meet/')) {
    const meetToken = window.location.pathname.slice('/meet/'.length);
    if (meetToken) return <MeetingGuestPage token={meetToken} />;
  }

  // The field portal -- /field and /field/join/<token>. Before the auth gate,
  // and this one stays outside it permanently: the people who use it are a
  // distributor's own marketers, they hold a token signed with a different
  // key, and no router in the ERP accepts it. Showing them the staff login
  // would be showing them a door that does not open for them.
  if (typeof window !== 'undefined'
      && window.location.pathname.startsWith('/field')) {
    return <FieldPortal path={window.location.pathname} />;
  }

  // Verifying a staff ID card -- /verify-staff/<token>. Before the auth
  // gate, and the person opening it is the furthest outside this company
  // of anybody the app serves: a hospital storekeeper or a security guard
  // with a phone pointed at the QR on the back of somebody's card. It
  // shows one word, a face and four fields, and nothing else in the ERP.
  if (typeof window !== 'undefined'
      && window.location.pathname.startsWith('/verify-staff/')) {
    const cardToken = window.location.pathname.slice('/verify-staff/'.length);
    if (cardToken) {
      return (
        <ErrorBoundary label="Staff card check">
          <Suspense fallback={<div style={{ padding: 32, fontFamily: 'sans-serif', color: '#475569' }}>Checking this card...</div>}>
            <VerifyStaff token={decodeURIComponent(cardToken)} />
          </Suspense>
        </ErrorBoundary>
      );
    }
  }

  // Recruitment -- /apply/<token>, /candidate/<token> and
  // /onboarding/<token>. All three before the auth gate, and all three for
  // the same reason: the token in the URL IS the credential, the people
  // opening them have no account, and showing them a staff login would be
  // showing them a door that does not open for them.
  //
  // /apply is forwarded by design -- it is an advert. /candidate and
  // /onboarding are not: one belongs to one applicant and the other to one
  // new employee, and each is shown exactly once when it is created.
  if (typeof window !== 'undefined') {
    const path = window.location.pathname;
    const publicRecruit = [
      ['/apply/', ApplyPage],
      ['/candidate/', CandidatePage],
      ['/onboarding/', OnboardPage],
    ];
    for (const [prefix, Page] of publicRecruit) {
      if (path.startsWith(prefix)) {
        const t = path.slice(prefix.length);
        if (t) {
          return (
            <ErrorBoundary label="This page">
              <Suspense fallback={<div style={{ padding: 32, fontFamily: 'sans-serif', color: '#475569' }}>Loading...</div>}>
                <Page token={decodeURIComponent(t)} />
              </Suspense>
            </ErrorBoundary>
          );
        }
      }
    }
  }

  // Captive portal route — render the Wi-Fi login page regardless of app auth.
  if (typeof window !== 'undefined' && window.location.pathname === '/wifi-login') {
    return (
      <WifiLogin
        onAuthenticated={(data) => {
          if (data && data.user) {
            setCurrentUser(data.user);
            setIsAuthenticated(true);
            window.history.replaceState({}, '', '/');
          }
        }}
      />
    );
  }

  if (!isAuthenticated) {
    return <Login onLoginSuccess={handleLoginSuccess} />;
  }
  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100vh', background: '#f3f4f6' }}>
      <nav style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '16px 24px', background: 'linear-gradient(135deg, #667eea 0%, #764ba2 100%)', color: 'white', boxShadow: '0 2px 8px rgba(0,0,0,0.1)' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '12px' }}>
          <img 
            src="/company-logo.png?v=20260118" 
            alt="AstroBSM StockMaster" 
            style={{ 
              width: '50px', 
              height: '50px', 
              objectFit: 'contain', 
              background: 'white', 
              padding: '6px', 
              borderRadius: '8px',
              boxShadow: '0 2px 4px rgba(0,0,0,0.1)'
            }}
            onError={(e) => { e.target.style.display = 'none'; }}
          />
          <h1 style={{ margin: 0, fontSize: '24px', fontWeight: 'bold' }}>AstroBSM StockMaster</h1>
          {/* Offline indicator */}
          {!online && (
            <span style={{ 
              marginLeft: '12px', 
              padding: '4px 10px', 
              background: '#ff6b6b', 
              borderRadius: '12px', 
              fontSize: '11px', 
              fontWeight: 600 
            }}>
              OFFLINE
            </span>
          )}
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: '24px' }}>
          <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-end' }}>
            <span style={{ fontWeight: 600, fontSize: '16px' }}>{currentUser?.full_name}</span>
            <span style={{ fontSize: '12px', opacity: 0.9, padding: '2px 8px', background: 'rgba(255,255,255,0.2)', borderRadius: '12px', marginTop: '4px' }}>
              {currentUser?.role?.replace('_', ' ').toUpperCase()}
            </span>
          </div>
          <div style={{ display: 'flex', gap: '12px' }}>
            {showInstallPrompt && (
              <button 
                onClick={handleInstallClick} 
                style={{ 
                  padding: '8px 16px', 
                  border: '2px solid white', 
                  background: 'rgba(255,255,255,0.2)', 
                  color: 'white', 
                  borderRadius: '6px', 
                  cursor: 'pointer', 
                  fontWeight: 600,
                  display: 'flex',
                  alignItems: 'center',
                  gap: '6px'
                }}
                title="Install ASTRO-ASIX as an app"
              >
                Install App
              </button>
            )}
            {/* Notification Settings Button with unread badge */}
            <button 
              onClick={() => setShowNotificationSettings(!showNotificationSettings)} 
              style={{ 
                padding: '8px 16px', 
                border: '2px solid white', 
                background: showNotificationSettings ? 'rgba(255,255,255,0.3)' : 'rgba(255,255,255,0.1)', 
                color: 'white', 
                borderRadius: '6px', 
                cursor: 'pointer', 
                fontWeight: 600,
                position: 'relative'
              }}
              title="Notification Settings"
            >
              <span role="img" aria-label="notifications">&#x1F514;</span>
              {(commUnread.notices + commUnread.messages_total) > 0 && (
                <span style={{
                  position:'absolute', top:'-6px', right:'-6px',
                  background:'#ef4444', color:'#fff', fontSize:'11px', fontWeight:700,
                  minWidth:'20px', height:'20px', borderRadius:'10px',
                  display:'flex', alignItems:'center', justifyContent:'center',
                  padding:'0 5px', border:'2px solid #764ba2',
                  animation:'badgePulse 2s infinite'
                }}>
                  {commUnread.notices + commUnread.messages_total > 99 ? '99+' : commUnread.notices + commUnread.messages_total}
                </span>
              )}
            </button>
            {currentUser?.role === 'admin' && (
              <button onClick={() => setShowSettings(!showSettings)} style={{ padding: '8px 16px', border: '2px solid white', background: 'rgba(255,255,255,0.1)', color: 'white', borderRadius: '6px', cursor: 'pointer', fontWeight: 600 }}>
                Settings
              </button>
            )}
            <button onClick={handleLogout} style={{ padding: '8px 16px', border: '2px solid white', background: 'rgba(255,255,255,0.1)', color: 'white', borderRadius: '6px', cursor: 'pointer', fontWeight: 600 }}>
              Logout
            </button>
          </div>
        </div>
      </nav>
      
      {/* Notification Settings Modal */}
      {showNotificationSettings && (
        <div style={{ 
          position: 'fixed', 
          top: 0, 
          left: 0, 
          right: 0, 
          bottom: 0, 
          background: 'rgba(0,0,0,0.5)', 
          display: 'flex', 
          alignItems: 'center', 
          justifyContent: 'center',
          zIndex: 1000 
        }}>
          <div style={{ 
            background: 'white', 
            borderRadius: '12px', 
            maxWidth: '500px', 
            width: '90%', 
            maxHeight: '80vh', 
            overflow: 'auto',
            boxShadow: '0 20px 50px rgba(0,0,0,0.3)'
          }}>
            <NotificationSettings onClose={() => setShowNotificationSettings(false)} />
          </div>
        </div>
      )}
      
      {/* WhatsApp-style Toast Notification */}
      {commToast && (
        <div onClick={() => setCommToast(null)} style={{
          position:'fixed', top:'80px', right:'24px', zIndex:9998,
          background: commToast.type === 'notice' ? 'linear-gradient(135deg, #1a3a8a, #3b7ddd)' : 'linear-gradient(135deg, #059669, #34d399)',
          color:'#fff', padding:'14px 20px', borderRadius:'12px',
          boxShadow:'0 8px 32px rgba(0,0,0,0.25)', cursor:'pointer',
          display:'flex', alignItems:'center', gap:'12px',
          animation:'toastSlideIn 0.4s ease-out', maxWidth:'360px',
          border:'1px solid rgba(255,255,255,0.2)'
        }}>
          <span style={{fontSize:'24px'}}>{commToast.type === 'notice' ? '\u{1F4CB}' : '\u{1F4AC}'}</span>
          <div>
            <div style={{fontWeight:700, fontSize:'14px'}}>{commToast.type === 'notice' ? 'New Notice' : 'New Message'}</div>
            <div style={{fontSize:'13px', opacity:0.9, marginTop:'2px'}}>{commToast.text}</div>
          </div>
          <span style={{marginLeft:'auto', fontSize:'18px', opacity:0.7}}>&times;</span>
        </div>
      )}

      {/* The six digits that authorise a transaction. Asked for at every
          sign-in until it is set, because the staff code on its own is
          four digits everybody has watched this person type. */}
      {currentUser?.transaction_pin?.applies
        && (currentUser.transaction_pin.must_set
            || currentUser.transaction_pin.must_change)
        && !pinDeferred && (
        <SetTransactionPin
          state={currentUser.transaction_pin}
          onDefer={currentUser.transaction_pin.must_change
            ? undefined : () => setPinDeferred(true)}
          onDone={() => {
            const updated = {
              ...currentUser,
              transaction_pin: { applies: true, is_set: true,
                                 must_set: false, must_change: false },
            };
            setCurrentUser(updated);
            try { localStorage.setItem('user', JSON.stringify(updated)); }
            catch (e) { /* a full quota must not break the sign-in */ }
          }}
        />
      )}

      <div style={{ flex: 1, overflow: 'auto', padding: '24px' }}>
        <ErrorBoundary label={showSettings ? 'Settings' : 'The application'}
          resetKey={showSettings ? 'settings' : 'app'}>
          {showSettings ? <Settings currentUser={currentUser} /> : (
            <Suspense fallback={<div style={{ padding: '24px', color: '#475569' }}>Loading...</div>}>
              <AppMain
                currentUser={currentUser}
                commUnread={commUnread}
                markNoticesSeen={markNoticesSeen}
                markMessagesSeen={markMessagesSeen}
              />
            </Suspense>
          )}
        </ErrorBoundary>
      </div>

      {/* Notification animation styles */}
      <style>{`
        @keyframes badgePulse {
          0%, 100% { transform: scale(1); }
          50% { transform: scale(1.15); }
        }
        @keyframes toastSlideIn {
          from { transform: translateX(120%); opacity: 0; }
          to { transform: translateX(0); opacity: 1; }
        }
      `}</style>
    </div>
  );
}

export default App;
