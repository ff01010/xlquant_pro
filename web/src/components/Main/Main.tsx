import React, { Suspense } from 'react';
import { Routes, Route, Navigate, useLocation } from 'react-router-dom';
import { motion, AnimatePresence } from 'framer-motion';
import PageLoading from '@/components/PageLoading/PageLoading';
import { useIsMobile } from '@/hooks/useIsMobile';
import { useSyncUserLocale } from '@/hooks/useSyncUserLocale';
import { ContextOverflowPill } from '@/components/ui/ContextOverflowPill';

const Dashboard = React.lazy(() => import('../../pages/Dashboard/DashboardRouter'));
const ChatAgent = React.lazy(() => import('../../pages/ChatAgent/ChatAgent'));
const MarketView = React.lazy(() => import('../../pages/MarketView/MarketView'));
const NewsDetailPage = React.lazy(() => import('../../pages/Detail/NewsDetailPage'));
const Automations = React.lazy(() => import('../../pages/Automations/Automations'));
const Settings = React.lazy(() => import('../../pages/Settings/Settings'));
const TrendForecastPage = React.lazy(() => import('../../pages/TrendForecast/TrendForecastPage'));
const HistoricalLabelsPage = React.lazy(() => import('../../pages/TrendForecast/HistoricalLabelsPage'));
const StockSelectionPage = React.lazy(() => import('../../pages/StockSelection/StockSelectionPage'));
const SmallCapSelectionPage = React.lazy(() => import('../../pages/SmallCapSelection/SmallCapSelectionPage'));
const NetProfitGapSelectionPage = React.lazy(() => import('../../pages/NetProfitGapSelection/NetProfitGapSelectionPage'));
const TripleVolumeSelectionPage = React.lazy(() => import('../../pages/TripleVolumeSelection/TripleVolumeSelectionPage'));
const ResearchLabPage = React.lazy(() => import('../../pages/ResearchLab/ResearchLabPage'));

function Main() {
  const location = useLocation();
  const isMobile = useIsMobile();
  useSyncUserLocale();
  // Key by top-level path segment so /chat sub-routes share a key (no re-animation)
  const pageKey = location.pathname.split('/')[1] || 'dashboard';

  const routes = (
    <Suspense fallback={<PageLoading variant="pane" />}>
      <Routes location={location}>
        <Route path="/dashboard" element={<Dashboard />} />
        <Route path="/chat" element={<ChatAgent />} />
        <Route path="/chat/t/:threadId/:taskId" element={<ChatAgent />} />
        <Route path="/chat/t/:threadId" element={<ChatAgent />} />
        <Route path="/chat/:workspaceId" element={<ChatAgent />} />
        <Route path="/market" element={<MarketView />} />
        <Route path="/trend-forecast" element={<TrendForecastPage />} />
        <Route path="/stock-selection" element={<Navigate to="/stock-selection/trend" replace />} />
        <Route path="/stock-selection/trend" element={<StockSelectionPage />} />
        <Route path="/stock-selection/small-cap" element={<SmallCapSelectionPage />} />
        <Route path="/stock-selection/net-profit-gap" element={<NetProfitGapSelectionPage />} />
        <Route path="/stock-selection/triple-volume" element={<TripleVolumeSelectionPage />} />
        <Route path="/small-cap-selection" element={<Navigate to="/stock-selection/small-cap" replace />} />
        <Route path="/research-lab" element={<ResearchLabPage />} />
        <Route path="/trend-forecast/labels" element={<HistoricalLabelsPage />} />
        <Route path="/automations" element={<Automations />} />
        <Route path="/settings" element={<Settings />} />
        <Route path="/news/:id" element={<NewsDetailPage />} />
        <Route path="*" element={<Navigate to="/dashboard" replace />} />
      </Routes>
    </Suspense>
  );

  // On mobile, skip AnimatePresence — instant page switches feel snappier
  if (isMobile) {
    return (
      <div className="main" style={{ height: '100%' }}>
        {routes}
        <ContextOverflowPill />
      </div>
    );
  }

  return (
    <div className="main">
      <AnimatePresence mode="wait">
        <motion.div
          key={pageKey}
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.15, ease: 'easeInOut' }}
          style={{ height: '100%' }}
        >
          {routes}
        </motion.div>
      </AnimatePresence>
      <ContextOverflowPill />
    </div>
  );
}

export default Main;
