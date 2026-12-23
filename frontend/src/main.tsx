// Must stay the first import: fills in crypto.randomUUID before any module uses it.
import './lib/polyfills';
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { BrowserRouter, HashRouter } from 'react-router';
import { ErrorBoundary } from './components/ErrorBoundary';
import { GoogleLoginScreen } from './components/GoogleLoginScreen';
import { accountStorageKey, setActiveAccount } from './lib/account-storage';
import { apiFetch, getApiKey, getBase, initApiBase } from './lib/api';
import { initAnalytics } from './lib/analytics';
import './index.css';

const isJarvizAndroid =
  typeof window !== 'undefined' && window.location.hostname === 'appassets.androidplatform.net';

function applyTheme() {
  try {
    const raw = localStorage.getItem(accountStorageKey('openjarvis-settings'));
    const settings = raw ? JSON.parse(raw) : {};
    const theme = settings.theme || (isJarvizAndroid ? 'dark' : 'system');
    if (theme === 'dark') {
      document.documentElement.classList.add('dark');
      document.documentElement.classList.remove('light');
    } else if (theme === 'light') {
      document.documentElement.classList.add('light');
      document.documentElement.classList.remove('dark');
    }
  } catch { /* use system default */ }
}

if (isJarvizAndroid) {
  document.title = 'JARVIZ AI';
  document.documentElement.classList.add('jarviz-android');
}

// Android browser: hide the status and navigation bars. Browsers allow this
// only after a tap, so each tap re-enters full screen if the user left it.
if (!isJarvizAndroid && !window.__TAURI_INTERNALS__ && /Android/i.test(navigator.userAgent)) {
  document.addEventListener('click', () => {
    if (!document.fullscreenElement) {
      document.documentElement.requestFullscreen?.({ navigationUI: 'hide' })?.catch(() => {});
    }
  });
}

const root = createRoot(document.getElementById('root')!);
const ANDROID_HANDOFF_STORAGE_KEY = 'jarviz-google-handoff';

function renderLogin(
  message: string,
  showLogin: boolean,
  onRetry?: () => void,
): void {
  root.render(
    <StrictMode>
      <ErrorBoundary>
        <GoogleLoginScreen
          message={message}
          showLogin={showLogin}
          onRetry={onRetry}
        />
      </ErrorBoundary>
    </StrictMode>,
  );
}

// Settings are stored per account, but the Android app needs the server address
// to stay available after switching to the signed-in account.
function activateAccount(subject: string | null): void {
  if (!isJarvizAndroid) {
    setActiveAccount(subject);
    return;
  }
  const apiUrl = getBase();
  const apiKey = getApiKey();
  setActiveAccount(subject);
  if (!subject || !apiUrl) return;
  try {
    const storageKey = accountStorageKey('openjarvis-settings');
    const settings = JSON.parse(localStorage.getItem(storageKey) || '{}');
    if (!settings.apiUrl) {
      localStorage.setItem(storageKey, JSON.stringify({
        theme: 'dark', ...settings, apiUrl, apiKey: settings.apiKey || apiKey,
      }));
    }
  } catch (error) {
    console.error('Could not keep the server address for this account', error);
  }
}

async function bootstrap(): Promise<void> {
  await initApiBase();
  if (isJarvizAndroid) {
    try {
      await exchangeAndroidGoogleLogin();
    } catch (error) {
      console.error('Could not complete Google sign-in in the Android app', error);
    }
  }
  if (!window.__TAURI_INTERNALS__) {
    try {
      const response = await apiFetch('/api/auth/session', {
        credentials: 'include',
        cache: 'no-store',
      });
      if (response.status === 404) {
        setActiveAccount(null);
      } else if (!response.ok) {
        throw new Error(`Authentication check failed (${response.status})`);
      } else if ((response.headers.get('content-type') || '').includes('application/json')) {
        const session = await response.json() as {
          enabled?: boolean;
          authenticated?: boolean;
          subject?: string | null;
        };
        if (session.enabled) {
          if (session.authenticated && session.subject) {
            activateAccount(session.subject);
          } else {
            setActiveAccount(null);
          }
        } else {
          setActiveAccount(null);
        }
      } else {
        setActiveAccount(null);
      }
    } catch {
      setActiveAccount(null);
    }
  } else {
    setActiveAccount(null);
  }

  applyTheme();
  void initAnalytics();
  const { default: App } = await import('./App');
  const Router = isJarvizAndroid ? HashRouter : BrowserRouter;
  root.render(
    <StrictMode>
      <ErrorBoundary>
        <Router>
          <App />
        </Router>
      </ErrorBoundary>
    </StrictMode>,
  );
}

// Returns true when a new Google sign-in was completed.
async function exchangeAndroidGoogleLogin(): Promise<boolean> {
  const code = window.JarvizAndroid?.consumeGoogleAuthCode();
  if (code) sessionStorage.setItem(ANDROID_HANDOFF_STORAGE_KEY, code);
  const pendingCode = sessionStorage.getItem(ANDROID_HANDOFF_STORAGE_KEY);
  if (!pendingCode) return false;
  const response = await apiFetch('/api/auth/google/mobile-exchange', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ code: pendingCode }),
    credentials: 'include',
    cache: 'no-store',
  });
  if (!response.ok) {
    throw new Error(`Google sign-in handoff failed (${response.status})`);
  }
  sessionStorage.removeItem(ANDROID_HANDOFF_STORAGE_KEY);
  return true;
}

function refreshAndroidSession(): void {
  void exchangeAndroidGoogleLogin()
    .then(async (signedIn) => {
      const response = await apiFetch('/api/auth/session', {
        credentials: 'include',
        cache: 'no-store',
      });
      if (!response.ok) {
        throw new Error(`Authentication check failed (${response.status})`);
      }
      const session = await response.json() as { authenticated?: boolean; subject?: string | null };
      activateAccount(session.authenticated && session.subject ? session.subject : null);
      // Reload so the UI and stored data switch to the signed-in account.
      if (signedIn) window.location.reload();
    })
    .catch((error: unknown) => {
      console.error('Could not complete Google sign-in in the Android app', error);
    });
}

window.addEventListener('jarviz:oauth-return', () => void refreshAndroidSession());
window.addEventListener('focus', () => {
  if (isJarvizAndroid) void refreshAndroidSession();
});

void bootstrap();
