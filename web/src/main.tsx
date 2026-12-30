import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import '@fontsource-variable/fraunces/full.css';
import '@fontsource-variable/fraunces/full-italic.css';
import '@fontsource-variable/instrument-sans/index.css';
import '@fontsource-variable/jetbrains-mono/index.css';
import './styles/tokens.css';
import './styles/base.css';
import './styles/shell.css';
import './styles/auth.css';
import './styles/library.css';
import './styles/overlays.css';
import './styles/player.css';
import './styles/print.css';
import './styles/settings.css';
import { App } from './App';

const container = document.getElementById('root');
if (!container) throw new Error('Root element missing');

const root = createRoot(container);
root.render(
  <StrictMode>
    <App />
  </StrictMode>,
);
