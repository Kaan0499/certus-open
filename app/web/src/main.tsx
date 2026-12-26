import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { BrowserRouter } from 'react-router-dom';
import { TooltipProvider } from '@/components/ui/tooltip';
import './index.css';
import App from './App';
import { PipelineProvider } from '@/state/PipelineContext';
import { BelegProvider } from '@/state/BelegContext';

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <BrowserRouter>
      <TooltipProvider>
        <PipelineProvider>
          <BelegProvider>
            <App />
          </BelegProvider>
        </PipelineProvider>
      </TooltipProvider>
    </BrowserRouter>
  </StrictMode>,
);
