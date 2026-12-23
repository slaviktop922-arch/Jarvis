import { useEffect, useState } from 'react';
import { Outlet, useNavigate } from 'react-router';
import { toast } from 'sonner';
import { ApprovalBell } from './ApprovalBell';
import { Sidebar } from './Sidebar/Sidebar';
import { SystemPulse } from './SystemPulse';
import { useAppStore } from '../lib/store';
import { apiFetch, checkApiAuthorization, checkHealth, getBase, isTauri } from '../lib/api';

export function Layout() {
  const sidebarOpen = useAppStore((s) => s.sidebarOpen);
  const systemPanelOpen = useAppStore((s) => s.systemPanelOpen);
  const apiUrl = useAppStore((s) => s.settings.apiUrl);
  const apiKey = useAppStore((s) => s.settings.apiKey);
  const [apiReachable, setApiReachable] = useState<boolean | null>(null);
  const [apiAuthStatus, setApiAuthStatus] = useState<
    'ok' | 'missing' | 'invalid' | 'unavailable'
  >('unavailable');
  const [googleAuthEnabled, setGoogleAuthEnabled] = useState(false);
  const [googleAuthenticated, setGoogleAuthenticated] = useState(false);

  useEffect(() => {
    if (isTauri()) return;
    apiFetch('/api/auth/session', { credentials: 'include', cache: 'no-store' })
      .then((response) => response.ok ? response.json() : null)
      .then((session: { enabled?: boolean; authenticated?: boolean } | null) => {
        setGoogleAuthEnabled(Boolean(session?.enabled));
        setGoogleAuthenticated(Boolean(session?.authenticated));
      })
      .catch(() => {
        setGoogleAuthEnabled(false);
        setGoogleAuthenticated(false);
      });
  }, []);

  useEffect(() => {
    const check = () => checkHealth().then(setApiReachable);
    checkApiAuthorization().then(setApiAuthStatus);
    check();
    const interval = setInterval(check, 30000);
    const onFocus = () => check();
    window.addEventListener('focus', onFocus);
    return () => {
      clearInterval(interval);
      window.removeEventListener('focus', onFocus);
    };
  }, [apiUrl, apiKey]);

  const navigate = useNavigate();
  const isJarvizAndroid = typeof window !== 'undefined' && window.location.hostname === 'appassets.androidplatform.net';
  const isMobileViewport = typeof window !== 'undefined'
    && (window.matchMedia?.('(max-width: 767px)').matches ?? false);
  const googleLoginUrl = isJarvizAndroid
    ? `${getBase().replace(/\/+$/, '')}/api/auth/google/start?client=android`
    : '/api/auth/google/start';

  return (
    <div className="flex flex-col h-full w-full overflow-hidden relative" style={{ paddingTop: '3px' }}>
      <div className="hud-backdrop" aria-hidden="true" />
      <SystemPulse apiReachable={apiReachable} />
      <ApprovalBell />

      {/* Health check banner */}
      {apiReachable === false && (
        <div
          className="flex items-center gap-3 px-4 py-2 text-sm shrink-0"
          style={{
            background: 'color-mix(in srgb, var(--color-error) 8%, transparent)',
            borderBottom: '1px solid color-mix(in srgb, var(--color-error) 15%, transparent)',
            color: 'var(--color-text)',
          }}
        >
          <span
            className="w-1.5 h-1.5 rounded-full shrink-0"
            style={{ background: 'var(--color-error)' }}
          />
          <span>{isJarvizAndroid ? 'Cannot reach Jarvis server' : 'Cannot reach Jarvis backend'}</span>
          <button
            onClick={() => navigate('/settings')}
            className="text-sm underline cursor-pointer ml-auto shrink-0"
            style={{ color: 'var(--color-accent)' }}
          >
            Change URL
          </button>
        </div>
      )}
      {(apiAuthStatus === 'missing' || apiAuthStatus === 'invalid') && (
        <div
          role="alert"
          className="flex items-center gap-3 px-4 py-2 text-sm shrink-0"
          style={{
            background: 'color-mix(in srgb, var(--color-error) 8%, transparent)',
            borderBottom: '1px solid color-mix(in srgb, var(--color-error) 15%, transparent)',
            color: 'var(--color-text)',
          }}
        >
          <span>
            {apiAuthStatus === 'missing'
              ? 'This server requires an API key. Enter OPENJARVIS_API_KEY from the Render service Environment settings.'
              : 'The API key is incorrect. Check OPENJARVIS_API_KEY in the Render service Environment settings.'}
          </span>
          <button
            onClick={() => navigate('/settings')}
            className="text-sm underline cursor-pointer ml-auto shrink-0"
            style={{ color: 'var(--color-accent)' }}
          >
            Open Settings
          </button>
        </div>
      )}

      {(isJarvizAndroid || (googleAuthEnabled && !googleAuthenticated)) && (
        <button
          type="button"
          onClick={() => {
            // The APK has no server of its own: a relative URL would resolve to
            // appassets.androidplatform.net and fail with ERR_NAME_NOT_RESOLVED.
            if (isJarvizAndroid && !getBase()) {
              toast.error('Enter your Jarvis server address first, then sign in with Google.');
              navigate('/settings');
              return;
            }
            window.location.assign(googleLoginUrl);
          }}
          className="fixed top-4 z-[60] flex min-h-10 items-center gap-3 rounded-md px-3.5 text-sm font-medium cursor-pointer transition-[right,background-color,box-shadow] duration-200 hover:bg-[#f8faff] hover:shadow-sm focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#4285f4]"
          style={{
            // Android draws edge-to-edge; put the login control below the camera cutout.
            top: isJarvizAndroid ? 80 : 16,
            right: !isMobileViewport && systemPanelOpen ? 296 : 16,
            background: '#fff',
            border: '1px solid #dadce0',
            color: '#3c4043',
            fontFamily: 'Roboto, Arial, sans-serif',
          }}
        >
          <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24">
            <path fill="#4285F4" d="M22.56 12.25c0-.78-.07-1.53-.2-2.25H12v4.26h5.92a5.06 5.06 0 0 1-2.2 3.32v2.77h3.57c2.08-1.92 3.27-4.74 3.27-8.1Z" />
            <path fill="#34A853" d="M12 23c2.97 0 5.46-.98 7.28-2.65l-3.57-2.77c-.99.66-2.25 1.06-3.71 1.06-2.86 0-5.29-1.93-6.16-4.53H2.15v2.84A11 11 0 0 0 12 23Z" />
            <path fill="#FBBC05" d="M5.84 14.11A6.6 6.6 0 0 1 5.5 12c0-.73.13-1.43.34-2.11V7.05H2.15A11 11 0 0 0 1 12c0 1.78.43 3.46 1.15 4.95l3.69-2.84Z" />
            <path fill="#EA4335" d="M12 5.36c1.62 0 3.06.56 4.21 1.64l3.15-3.15C17.45 2.09 14.97 1 12 1a11 11 0 0 0-9.85 6.05l3.69 2.84C6.71 7.29 9.14 5.36 12 5.36Z" />
          </svg>
          <span>Sign in with Google</span>
        </button>
      )}

      <div className="flex flex-1 min-h-0 relative z-10">
        <Sidebar />
        {sidebarOpen && (
          <div
            className="fixed inset-0 z-20 bg-black/40 md:hidden"
            onClick={() => useAppStore.getState().setSidebarOpen(false)}
          />
        )}
        <main className="flex-1 flex flex-col min-w-0 h-full relative overflow-hidden" style={{ background: 'transparent' }}>
          <div className="flex-1 flex flex-col min-w-0 min-h-0 relative z-[2]">
            <Outlet />
          </div>
        </main>
      </div>
    </div>
  );
}
