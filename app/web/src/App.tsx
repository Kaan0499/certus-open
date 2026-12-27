import { lazy, Suspense } from 'react';
import { Navigate, Route, Routes } from 'react-router-dom';
import { RequireAuth } from '@/components/auth/RequireAuth';
import { AppShell } from '@/components/shell/AppShell';
import { UploadScreen } from '@/screens/upload/UploadScreen';
import { PipelineScreen } from '@/screens/pipeline/PipelineScreen';
import { ReviewScreen } from '@/screens/review/ReviewScreen';
import { HomeScreen } from '@/screens/home/HomeScreen';
import { PreisspiegelScreen } from '@/screens/preisspiegel/PreisspiegelScreen';
import { lt } from '@/lib/i18n';

const LoginScreen = lazy(() =>
  import('@/screens/auth/LoginScreen').then((m) => ({ default: m.LoginScreen })),
);
const RegisterScreen = lazy(() =>
  import('@/screens/auth/RegisterScreen').then((m) => ({ default: m.RegisterScreen })),
);
const AcceptInviteScreen = lazy(() =>
  import('@/screens/auth/AcceptInviteScreen').then((m) => ({ default: m.AcceptInviteScreen })),
);
const OnboardingScreen = lazy(() =>
  import('@/screens/onboarding/OnboardingScreen').then((m) => ({ default: m.OnboardingScreen })),
);
const GuideScreen = lazy(() =>
  import('@/screens/guide/GuideScreen').then((m) => ({ default: m.GuideScreen })),
);
const MarketOverviewScreen = lazy(() =>
  import('@/screens/market/MarketOverviewScreen').then((m) => ({
    default: m.MarketOverviewScreen,
  })),
);
const DiscoveryScreen = lazy(() =>
  import('@/screens/discovery/DiscoveryScreen').then((m) => ({
    default: m.DiscoveryScreen,
  })),
);
const ComplianceScreen = lazy(() =>
  import('@/screens/compliance/ComplianceScreen').then((m) => ({ default: m.ComplianceScreen })),
);
const TendersScreen = lazy(() =>
  import('@/screens/tenders/TendersScreen').then((m) => ({ default: m.TendersScreen })),
);
const SuppliersScreen = lazy(() =>
  import('@/screens/suppliers/SuppliersScreen').then((m) => ({ default: m.SuppliersScreen })),
);
const OutreachScreen = lazy(() =>
  import('@/screens/outreach/OutreachScreen').then((m) => ({ default: m.OutreachScreen })),
);
const AuditScreen = lazy(() =>
  import('@/screens/audit/AuditScreen').then((m) => ({ default: m.AuditScreen })),
);
const PricingScreen = lazy(() =>
  import('@/screens/pricing/PricingScreen').then((m) => ({ default: m.PricingScreen })),
);
const PlansScreen = lazy(() =>
  import('@/screens/billing/PlansScreen').then((m) => ({ default: m.PlansScreen })),
);
const TeamScreen = lazy(() =>
  import('@/screens/team/TeamScreen').then((m) => ({ default: m.TeamScreen })),
);

function LoadingFallback() {
  return (
    <div className="flex min-h-screen items-center justify-center">
      <p className="text-sm text-ink-2">{lt('Wird geladen …', 'Loading …')}</p>
    </div>
  );
}

export default function App() {
  return (
    <Suspense fallback={<LoadingFallback />}>
      <Routes>
        <Route path="/login" element={<LoginScreen />} />
        <Route path="/register" element={<RegisterScreen />} />
        <Route path="/invite/accept" element={<AcceptInviteScreen />} />
        <Route
          path="/onboarding"
          element={
            <RequireAuth>
              <OnboardingScreen />
            </RequireAuth>
          }
        />
        <Route
          element={
            <RequireAuth>
              <AppShell />
            </RequireAuth>
          }
        >
          <Route path="/tenders" element={<TendersScreen />} />
          <Route path="/home" element={<HomeScreen />} />
          <Route path="/guide" element={<GuideScreen />} />
          <Route path="/upload" element={<UploadScreen />} />
          <Route path="/pipeline" element={<PipelineScreen />} />
          <Route path="/review" element={<ReviewScreen />} />
          <Route path="/pricing" element={<PricingScreen />} />
          <Route path="/preisspiegel" element={<PreisspiegelScreen />} />
          <Route path="/market" element={<MarketOverviewScreen />} />
          <Route path="/discovery" element={<DiscoveryScreen />} />
          <Route path="/compliance" element={<ComplianceScreen />} />
          <Route path="/suppliers" element={<SuppliersScreen />} />
          <Route path="/outreach" element={<OutreachScreen />} />
          <Route path="/audit" element={<AuditScreen />} />
          <Route path="/billing" element={<PlansScreen />} />
          <Route path="/team" element={<TeamScreen />} />
        </Route>
        <Route path="*" element={<Navigate to="/home" replace />} />
      </Routes>
    </Suspense>
  );
}
