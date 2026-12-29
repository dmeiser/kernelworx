import '@fontsource/atkinson-hyperlegible/400.css';
import '@fontsource/atkinson-hyperlegible/400-italic.css';
import '@fontsource/atkinson-hyperlegible/700.css';
import '@fontsource/atkinson-hyperlegible/700-italic.css';
import '@fontsource/bricolage-grotesque/400.css';
import '@fontsource/bricolage-grotesque/600.css';
import '@fontsource/bricolage-grotesque/700.css';
import '@fontsource/bricolage-grotesque/800.css';

import '../../../docs/branding/system/variables.css';
import '../styles/kw-ui.css';
import '../lib/amplify';

import Alpine from '@alpinejs/csp';
import htmx from 'htmx.org';
import { registerAuthIslands } from '../islands/auth-island';
import { registerMediaAdminIslands } from '../islands/media-admin-island';
import { registerPosIslands } from '../islands/pos-island';
import { registerReportIslands } from '../islands/report-island';
import { registerAlpineComponents } from './alpineComponents';
import { mountDevFooter } from './devFooter';
import { installFormInteractions } from './formInteractions';
import { installAuthHubListener, installHtmxBridge } from './htmxBridge';
import { installRouterListeners, renderCurrentRoute } from './router';
import { installToastListeners } from './toast';

export function configureHtmx(): void {
  htmx.config.includeIndicatorStyles = false;
  htmx.config.selfRequestsOnly = true;
  htmx.config.historyEnabled = false;
  htmx.config.historyCacheSize = 0;
  htmx.config.allowScriptTags = false;
  htmx.config.allowEval = false;
}

export function bootstrapShell(): void {
  registerAuthIslands();
  registerMediaAdminIslands();
  registerPosIslands();
  registerReportIslands();
  configureHtmx();
  installAuthHubListener();
  installToastListeners();
  installHtmxBridge();
  installFormInteractions();
  registerAlpineComponents(Alpine);
  Alpine.start();
  mountDevFooter();
  installRouterListeners();
  void renderCurrentRoute(window.location.pathname);
}

bootstrapShell();
