import {SessionGate} from './components/SessionGate';
import './upgrade11.css';
import React from 'react';
import { createRoot } from 'react-dom/client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { BrowserRouter } from 'react-router-dom';
import App from './App';
import './styles.css';
import './upgrade95.css';

export const queryClient = new QueryClient({defaultOptions: {queries: {retry: 1, staleTime: 4000, refetchOnWindowFocus: true}}});
createRoot(document.getElementById('root')!).render(
  <React.StrictMode><QueryClientProvider client={queryClient}><BrowserRouter basename="/app"><SessionGate><App /></SessionGate></BrowserRouter></QueryClientProvider></React.StrictMode>,
);
import './workspace.css';
import './interactions.css';
import './overview.css';
import './investigations.css';
import './accounts.css';
import './sota.css';
import './payment-review.css';
