
import { useEffect, useState } from 'react';
import { Outlet, useNavigate } from 'react-router';
import { PanelRightClose, PanelRightOpen } from 'lucide-react';
import { ApprovalBell } from './ApprovalBell';
import { Sidebar } from './Sidebar/Sidebar';
import { AccountModal } from './AccountModal';
import { useAppStore } from '../lib/store';
import { apiFetch, checkApiAuthorization, checkHealth, getBase, isTauri } from '../lib/api';

export function Layout() {
  const sidebarOpen = useAppStore((s) => s.sidebarOpen);
  const apiUrl = useAppStore((s) => s.settings.apiUrl);
  const apiKey = useAppStore((s) => s.settings.apiKey);
  const systemPanelOpen = useAppStore((s) => s.systemPanelOpen);
  const toggleSystemPanel = useAppStore((s) => s.toggleSystemPanel);

  const [apiReachable, setApiReachable] = useState<boolean | null>(null);
  const [apiAuthStatus, setApiAuthStatus] = useState<
    'ok' | 'missing' | 'invalid' | 'unavailable'
  >('unavailable');
  const [googleAuthEnabled, setGoogleAuthEnabled] = useState(false);
  const [accountEmail, setAccountEmail] = useState<string | null>(null);
  const [accountOpen, setAccountOpen] = useState(false);

  const navigate = useNavigate();

  const isJarvizAndroid =
    typeof window !== 'undefined' &&
    window.location.hostname === 'appassets.androidplatform.net';

  const googleLoginUrl = isJarvizAndroid
    ? `${getBase().replace(/\/+$/, '')}/api/auth/google/start?client=android`
    : '/api/auth/google/start';

  useEffect(() => {
    if (isTauri()) return;

    apiFetch('/api/auth/session', {
      credentials: 'include',
      cache: 'no-store',
    })
      .then((response) => response.ok ? response.json() : null)
      .then((session: {
        enabled?: boolean;
        authenticated?: boolean;
        email?: string | null;
      } | null) => {
        setGoogleAuthEnabled(Boolean(session?.enabled));
        setAccountEmail(session?.authenticated ? session.email ?? null : null);
      })
      .catch(() => {
        setGoogleAuthEnabled(false);
        setAccountEmail(null);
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

  const PanelIcon = systemPanelOpen ? PanelRightClose : PanelRightOpen;

  return (
    <div className="flex flex-col h-full w-full overflow-hidden relative">
      <div className="hud-backdrop" aria-hidden="true" />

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
          <span>
            {isJarvizAndroid
              ? 'Cannot reach Jarvis server'
              : 'Cannot reach Jarvis backend'}
          </span>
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

      <div className="flex flex-1 min-h-0 relative z-10">
        <Sidebar />

        {sidebarOpen && (
          <div
            className="fixed inset-0 z-40 bg-black/40 md:hidden"
            onClick={() => useAppStore.getState().setSidebarOpen(false)}
          />
        )}

        <main
          className="flex-1 flex flex-col min-w-0 h-full relative overflow-hidden"
          style={{ background: 'transparent' }}
        >
          {/* Top-right navigation controls */}
          <div className="relative z-30 flex shrink-0 flex-col items-end gap-2 px-3 pt-3 pb-2">
            <div className="flex items-center justify-end gap-2">
              <ApprovalBell />

              <button
                type="button"
                onClick={toggleSystemPanel}
                className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg transition-colors cursor-pointer"
                title={`${systemPanelOpen ? 'Hide' : 'Show'} system panel (${navigator.platform.includes('Mac') ? '⌘' : 'Ctrl'}+I)`}
                aria-label={`${systemPanelOpen ? 'Hide' : 'Show'} system panel`}
                style={{
                  color: 'var(--color-text-secondary)',
                  background: systemPanelOpen
                    ? 'var(--color-bg-tertiary)'
                    : 'transparent',
                }}
              >
                <PanelIcon size={17} />
              </button>
            </div>

            {(isJarvizAndroid || googleAuthEnabled) && (
              <button
                type="button"
                onClick={() => setAccountOpen(true)}
                className="flex min-h-9 max-w-full min-w-0 items-center justify-center rounded-md px-3 text-sm font-medium cursor-pointer"
                style={{
                  background: '#fff',
                  border: '1px solid #dadce0',
                  color: '#3c4043',
                }}
              >
                <span className="truncate">
                  {accountEmail ?? 'Sign in with Google'}
                </span>
              </button>
            )}
          </div>

          <div className="flex-1 flex flex-col min-w-0 min-h-0 relative z-[2]">
            <Outlet />
          </div>
        </main>
      </div>

      <AccountModal
        open={accountOpen}
        onOpenChange={setAccountOpen}
        email={accountEmail}
        needsServer={isJarvizAndroid && !getBase()}
        onGoogle={() => window.location.assign(googleLoginUrl)}
        onOpenSettings={() => {
          setAccountOpen(false);
          navigate('/settings');
        }}
      />
    </div>
  );
}
