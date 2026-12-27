/* cspell:ignore appbar */
import { createIcon, createWordmark, el } from './dom';
import {
  FAQ_ITEMS,
  FEATURE_ZIGS,
  PROBLEM_ITEMS,
  STAT_ITEMS,
  STEP_ITEMS,
  STORY_PARAGRAPHS,
  VALUE_PILLARS,
  type FaqItem,
  type FeatureZigItem,
  type StepItem,
} from './landingContent';

const SPONSOR_URL = 'https://github.com/sponsors/dmeiser';
const SOURCE_URL = 'https://github.com/dmeiser/kernelworx';
const PRIVACY_EMAIL = 'privacy@kernelworx.app';

function createExternalLink(href: string, text: string, className?: string): HTMLAnchorElement {
  return el('a', {
    className,
    text,
    attrs: { href, target: '_blank', rel: 'noopener noreferrer' },
  });
}

function createLandingHeader(isHome: boolean): HTMLElement {
  const hash = (id: string) => (isHome ? `#${id}` : `/#${id}`);
  const nav = el('div', {
    className: 'kw-landing-nav',
    children: [
      el('a', { text: 'How it works', attrs: { href: hash('how-it-works') } }),
      el('a', { text: 'Features', attrs: { href: hash('features') } }),
      el('a', { text: 'Our story', attrs: { href: '/story', 'data-nav': true } }),
      el('a', { text: 'FAQ', attrs: { href: hash('faq') } }),
    ],
  });
  const actions = el('div', {
    className: 'kw-landing-header-actions',
    children: [
      el('button', {
        className: 'kw-btn kw-btn--text kw-btn--sm',
        text: 'Sign in',
        attrs: { type: 'button', 'data-nav': '/login' },
      }),
      el('button', {
        className: 'kw-btn kw-btn--primary kw-btn--sm',
        text: 'Get started',
        attrs: { type: 'button', 'data-nav': '/login' },
      }),
    ],
  });
  return el('header', {
    className: 'kw-appbar kw-appbar--sticky',
    children: [
      el('div', {
        className: 'kw-landing-header-inner',
        children: [createWordmark('/', 'button'), nav, actions],
      }),
    ],
  });
}

function createFooterColumn(heading: string, links: HTMLAnchorElement[]): HTMLElement {
  return el('div', {
    children: [
      el('h6', { className: 'kw-footer-heading', text: heading }),
      el('div', { className: 'kw-footer-links', children: links }),
    ],
  });
}

function createLandingFooter(): HTMLElement {
  const brandCol = el('div', {
    className: 'kw-stack kw-stack--sm',
    children: [
      el('h6', {
        className: 'kw-footer-wordmark',
        children: [
          el('span', { className: 'kw-wordmark-kernel', text: 'Kernel' }),
          el('span', { className: 'kw-wordmark-worx', text: 'Worx' }),
        ],
      }),
      el('p', {
        className: 'kw-body2',
        text: 'Track orders, manage sellers, and generate reports for your Scouting America popcorn sale — all in one simple, secure place.',
      }),
    ],
  });
  const productCol = createFooterColumn('Product', [
    el('a', { text: 'How it works', attrs: { href: '/#how-it-works' } }),
    el('a', { text: 'Features', attrs: { href: '/#features' } }),
    el('a', { text: 'Our story', attrs: { href: '/story', 'data-nav': true } }),
    el('a', { text: 'FAQ', attrs: { href: '/#faq' } }),
  ]);
  const projectCol = createFooterColumn('Project', [
    createExternalLink(SPONSOR_URL, 'Sponsor'),
    createExternalLink(SOURCE_URL, 'Source'),
  ]);
  const resourcesCol = createFooterColumn('Resources', [
    el('a', { text: 'Privacy', attrs: { href: '/privacy', 'data-nav': true } }),
    el('a', { text: 'Contact', attrs: { href: `mailto:${PRIVACY_EMAIL}` } }),
  ]);
  return el('footer', {
    className: 'kw-footer',
    children: [
      el('div', {
        className: 'kw-container',
        children: [
          el('div', { className: 'kw-footer-grid', children: [brandCol, productCol, projectCol, resourcesCol] }),
          el('div', { className: 'kw-footer-bottom', text: '© KernelWorx · Popcorn Sales Made Easy' }),
        ],
      }),
    ],
  });
}

function createBrowserFrame(imageSrc: string, alt: string, hero = false): HTMLDivElement {
  return el('div', {
    className: 'kw-browser-frame',
    children: [
      el('div', {
        className: 'kw-browser-bar',
        children: [
          el('div', {
            className: 'kw-browser-dots',
            children: [
              el('span', { className: 'kw-browser-dot kw-browser-dot--red' }),
              el('span', { className: 'kw-browser-dot kw-browser-dot--yellow' }),
              el('span', { className: 'kw-browser-dot kw-browser-dot--green' }),
            ],
          }),
          el('div', { className: 'kw-browser-url', text: 'kernelworx.com' }),
        ],
      }),
      el('img', {
        className: hero ? 'kw-frame-img kw-frame-img--hero' : 'kw-frame-img',
        attrs: { src: imageSrc, alt },
      }),
    ],
  });
}

function createSectionHead(kicker: string, title: string, subtitle: string): HTMLDivElement {
  return el('div', {
    className: 'kw-section-head kw-stack kw-stack--sm',
    children: [
      el('span', { className: 'kw-overline', text: kicker }),
      el('h2', { text: title }),
      subtitle ? el('p', { className: 'kw-subtitle1', text: subtitle }) : null,
    ],
  });
}

function createStepSvg(stepNumber: number): SVGSVGElement {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('viewBox', '0 0 124 108');
  svg.setAttribute('width', '100%');
  svg.setAttribute('height', '100%');
  svg.setAttribute('aria-hidden', 'true');
  const markup =
    stepNumber === 1
      ? '<rect x="14" y="40" width="92" height="9" rx="4.5" fill="#595959"></rect><rect x="14" y="58" width="58" height="9" rx="4.5" fill="#595959"></rect><rect x="14" y="80" width="40" height="14" rx="7" fill="#1976d2"></rect>'
      : stepNumber === 2
        ? '<rect x="14" y="38" width="44" height="38" rx="6" fill="none" stroke="#595959" stroke-width="2"></rect><rect x="66" y="38" width="44" height="38" rx="6" fill="none" stroke="#1976d2" stroke-width="2"></rect><rect x="14" y="84" width="96" height="9" rx="4.5" fill="#595959"></rect>'
        : '<path d="M16 70l20 16 28-44" fill="none" stroke="#1976d2" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"></path><rect x="72" y="44" width="38" height="9" rx="4.5" fill="#595959"></rect><rect x="72" y="64" width="26" height="9" rx="4.5" fill="#595959"></rect>';
  // Static decorative SVG shapes for the three marketing steps.
  svg.innerHTML = markup;
  return svg;
}

function createStepCard(step: StepItem): HTMLElement {
  return el('div', {
    className: 'kw-stack',
    children: [
      el('div', { className: 'kw-step-illustration', children: [createStepSvg(step.number)] }),
      el('div', {
        className: 'kw-stack kw-stack--sm',
        children: [
          el('div', {
            className: 'kw-row',
            children: [
              el('span', { className: 'kw-step-badge', text: String(step.number) }),
              el('h5', { className: 'kw-h5', text: step.title }),
            ],
          }),
          el('p', { className: 'kw-body2', text: step.description }),
        ],
      }),
    ],
  });
}

function createFeatureZig(item: FeatureZigItem): HTMLElement {
  const copy = el('div', {
    className: 'kw-feature-copy kw-stack kw-stack--sm',
    children: [
      el('span', { className: 'kw-overline', text: item.kicker }),
      el('h3', { text: item.title }),
      el('p', { className: 'kw-subtitle1', text: item.description }),
    ],
  });
  const media = el('div', {
    className: 'kw-feature-media',
    children: [createBrowserFrame(item.image, item.imageAlt)],
  });
  return el('div', {
    className: item.reverse ? 'kw-feature-zig kw-feature-zig--reverse' : 'kw-feature-zig',
    children: [copy, media],
  });
}

function createFaqItem(item: FaqItem, isOpen: boolean): HTMLDivElement {
  const answerBody = el('p', { className: 'kw-body2' });
  if (item.hasAccountLinks) {
    answerBody.append(
      'You can delete your account from ',
      el('a', { text: 'Account Settings', attrs: { href: '/account/settings', 'data-nav': true } }),
      ', or email ',
      el('a', { text: PRIVACY_EMAIL, attrs: { href: `mailto:${PRIVACY_EMAIL}` } }),
      ' for assistance.',
    );
  } else {
    answerBody.textContent = item.answer;
  }
  const trigger = el('button', {
    className: 'kw-accordion-trigger',
    attrs: { type: 'button', 'aria-expanded': isOpen ? 'true' : 'false' },
    children: [
      el('h6', { className: 'kw-accordion-title', text: item.question }),
      el('span', { className: 'kw-accordion-icon', children: [createIcon('Add')] }),
    ],
  });
  const body = el('div', {
    className: 'kw-accordion-body',
    attrs: { hidden: !isOpen },
    children: [answerBody],
  });
  const wrapper = el('div', {
    className: 'kw-accordion',
    attrs: { 'data-open': isOpen ? 'true' : 'false' },
    children: [el('h3', { className: 'kw-accordion-heading', children: [trigger] }), body],
  });
  trigger.addEventListener('click', () => {
    const nextOpen = trigger.getAttribute('aria-expanded') !== 'true';
    trigger.setAttribute('aria-expanded', nextOpen ? 'true' : 'false');
    wrapper.setAttribute('data-open', nextOpen ? 'true' : 'false');
    body.hidden = !nextOpen;
  });
  return wrapper;
}

function buildLandingMain(): HTMLElement {
  const hero = el('section', {
    className: 'kw-landing-hero',
    children: [
      el('div', {
        className: 'kw-hero-inner',
        children: [
          el('h1', {
            className: 'kw-hero-title',
            children: ['Use it on your own.', document.createElement('br'), 'Use it with the Pack.'],
          }),
          el('p', {
            className: 'kw-hero-subtitle',
            text: 'Track orders, manage sellers, and generate reports for your Scouting America popcorn sale — all in one simple, secure place.',
          }),
          el('div', {
            className: 'kw-row kw-row--center',
            children: [
              el('button', {
                className: 'kw-btn kw-btn--primary kw-btn--lg',
                text: 'Get started',
                attrs: { type: 'button', 'data-nav': '/login' },
              }),
              el('a', {
                className: 'kw-btn kw-btn--outlined kw-btn--lg',
                text: 'See how it works',
                attrs: { href: '#how-it-works' },
              }),
            ],
          }),
          el('p', { className: 'kw-caption', text: 'Always free · 2-minute setup' }),
        ],
      }),
      el('div', {
        className: 'kw-hero-frame',
        children: [createBrowserFrame('/marketing/home-page.png', 'KernelWorx dashboard preview', true)],
      }),
    ],
  });

  const trust = el('div', {
    className: 'kw-container kw-text-center',
    children: [el('p', { className: 'kw-body2', text: 'Made by a Scout parent, for Scout parents.' })],
  });

  const problem = el('section', {
    className: 'kw-section',
    children: [
      el('div', {
        className: 'kw-container',
        children: [
          createSectionHead(
            'Popcorn season',
            "It's a lot to keep straight.",
            'Most units still juggle paper forms, mixed payments, and the same question: are we sure these numbers are right?',
          ),
          el('div', {
            className: 'kw-grid-3',
            children: PROBLEM_ITEMS.map((item) =>
              el('div', {
                className: 'kw-card',
                children: [
                  el('div', {
                    className: 'kw-card-content',
                    children: [
                      el('div', {
                        className: 'kw-row',
                        children: [
                          el('span', { className: 'kw-problem-dot' }),
                          el('div', {
                            children: [
                              el('h5', { className: 'kw-h5', text: item.title }),
                              el('p', { className: 'kw-body2', text: item.text }),
                            ],
                          }),
                        ],
                      }),
                    ],
                  }),
                ],
              }),
            ),
          }),
        ],
      }),
    ],
  });

  const pillars = el('section', {
    className: 'kw-section kw-section--paper',
    children: [
      el('div', {
        className: 'kw-container',
        children: [
          createSectionHead(
            'What KernelWorx does',
            'One place for the whole sale.',
            'Seller profiles, orders, and payments — together, so you can focus on helping your Scout.',
          ),
          el('div', {
            className: 'kw-grid-3',
            children: VALUE_PILLARS.map((pillar) =>
              el('div', {
                className: 'kw-card',
                children: [
                  el('div', {
                    className: 'kw-card-content kw-stack',
                    children: [
                      el('span', { className: 'kw-pillar-icon', children: [createIcon(pillar.icon, 'kw-icon--sm')] }),
                      el('h5', { className: 'kw-h5', text: pillar.title }),
                      el('p', { className: 'kw-body2', text: pillar.description }),
                    ],
                  }),
                ],
              }),
            ),
          }),
        ],
      }),
    ],
  });

  const howItWorks = el('section', {
    className: 'kw-section',
    attrs: { id: 'how-it-works' },
    children: [
      el('div', {
        className: 'kw-container',
        children: [
          createSectionHead(
            'How it works',
            'Up and running in three steps',
            'Set up your unit, add your Scouts, and start selling.',
          ),
          el('div', { className: 'kw-grid-3', children: STEP_ITEMS.map(createStepCard) }),
        ],
      }),
    ],
  });

  const midCta = el('div', {
    className: 'kw-container',
    children: [
      el('div', {
        className: 'kw-mid-cta',
        children: [
          el('div', {
            children: [
              el('h3', { className: 'kw-mid-cta-title', text: 'Set up your unit in minutes' }),
              el('p', { className: 'kw-body2', text: 'Always free · 2-minute setup' }),
            ],
          }),
          el('button', {
            className: 'kw-btn kw-btn--primary kw-btn--lg',
            text: 'Get started',
            attrs: { type: 'button', 'data-nav': '/login' },
          }),
        ],
      }),
    ],
  });

  const features = el('section', {
    className: 'kw-section kw-section--paper',
    attrs: { id: 'features' },
    children: [
      el('div', {
        className: 'kw-container kw-stack kw-stack--lg',
        children: [
          createSectionHead(
            'A closer look',
            'Built for the way real units work',
            'Designed to save time for parents, Scouts, and Pack volunteers.',
          ),
          ...FEATURE_ZIGS.map(createFeatureZig),
        ],
      }),
    ],
  });

  const stats = el('section', {
    className: 'kw-stats-band',
    children: [
      el('div', {
        className: 'kw-container',
        children: [
          el('div', {
            className: 'kw-grid-3 kw-text-center',
            children: STAT_ITEMS.map((stat) =>
              el('div', {
                children: [
                  el('h2', { className: 'kw-stats-value', text: stat.value }),
                  el('div', { className: 'kw-stats-label', text: stat.label }),
                ],
              }),
            ),
          }),
        ],
      }),
    ],
  });

  const faq = el('section', {
    className: 'kw-section kw-section--paper',
    attrs: { id: 'faq' },
    children: [
      el('div', {
        className: 'kw-container kw-container--md',
        children: [
          createSectionHead('Before you ask', 'Your questions, answered', ''),
          ...FAQ_ITEMS.map((item, idx) => createFaqItem(item, idx === 0)),
        ],
      }),
    ],
  });

  const finalCta = el('section', {
    className: 'kw-section',
    children: [
      el('div', {
        className: 'kw-container',
        children: [
          el('div', {
            className: 'kw-final-cta',
            children: [
              el('h2', { className: 'kw-final-cta-title', text: 'Start selling smarter with KernelWorx today' }),
              el('p', {
                className: 'kw-final-cta-copy',
                text: 'Built for parents and Units. Use it on your own or with the whole pack.',
              }),
              el('div', {
                className: 'kw-row kw-row--center',
                children: [
                  el('button', {
                    className: 'kw-btn kw-btn--inverse kw-btn--lg',
                    text: 'Get started',
                    attrs: { type: 'button', 'data-nav': '/login' },
                  }),
                  el('a', {
                    className: 'kw-btn kw-btn--inverse-text kw-btn--lg',
                    attrs: { href: SPONSOR_URL, target: '_blank', rel: 'noopener noreferrer' },
                    children: [createIcon('Favorite', 'kw-icon--sm'), 'Sponsor KernelWorx'],
                  }),
                ],
              }),
              el('p', { className: 'kw-stats-label', text: 'Always free · Open source' }),
            ],
          }),
        ],
      }),
    ],
  });

  return el('main', {
    children: [hero, trust, problem, pillars, howItWorks, midCta, features, stats, faq, finalCta],
  });
}

export function renderLandingPage(): HTMLElement {
  return el('div', {
    className: 'kw-landing',
    children: [createLandingHeader(true), buildLandingMain(), createLandingFooter()],
  });
}

function createBulletList(items: readonly string[]): HTMLUListElement {
  return el('ul', {
    className: 'kw-list kw-body2',
    children: items.map((text) => el('li', { text })),
  });
}

export function renderPrivacyPage(): HTMLElement {
  const content = el('div', {
    className: 'kw-card-content kw-card-content--lg kw-stack',
    children: [
      el('span', { className: 'kw-overline', text: 'Legal' }),
      el('h1', { className: 'kw-h4', text: 'Privacy Policy' }),
      el('p', { className: 'kw-body2', text: 'Last Updated: January 23, 2026' }),
      el('hr', { className: 'kw-divider kw-divider--full' }),
      el('h6', { className: 'kw-h6', text: 'About This Service' }),
      el('p', {
        className: 'kw-body1',
        text: 'KernelWorx is a volunteer-run application designed to help Scouting America units manage their popcorn fundraising campaigns. This service is provided free of charge to support youth development programs.',
      }),
      el('h6', { className: 'kw-h6', text: 'Information We Collect' }),
      el('p', { className: 'kw-body1', text: 'We collect only the information necessary to provide the service:' }),
      createBulletList([
        'Account Information: Email address, name, and authentication credentials (if using email/password login)',
        'Seller Profiles: Names of Scouts you create profiles for (first name, last name, optional unit/den information)',
        'Campaign Data: Product catalogs, orders, customer information (names, amounts), and sales reports',
        'Social Login: If you use Google or Facebook to sign in, we receive your email and name from those providers',
      ]),
      el('h6', { className: 'kw-h6', text: 'How We Use Your Information' }),
      createBulletList([
        'Provide the popcorn sales management service',
        'Allow you to track and manage fundraising campaigns',
        'Enable sharing of profiles with other adult leaders (when you grant permission)',
        'Generate sales reports and QR codes for payment collection',
      ]),
      el('h6', { className: 'kw-h6', text: 'Data Storage and Security' }),
      el('p', {
        className: 'kw-body1',
        text: 'Your data is stored securely in AWS (Amazon Web Services) using industry-standard encryption. We do not sell, rent, or share your personal information with third parties except as required to operate the service (e.g., AWS hosting).',
      }),
      el('h6', { className: 'kw-h6', text: 'Data Retention' }),
      el('p', {
        className: 'kw-body1',
        text: 'We retain your data for as long as you maintain an active account. You may delete your account and all associated data at any time (see "Your Data Deletion Rights" below).',
      }),
      el('h6', { className: 'kw-h6', text: 'Third-Party Services' }),
      createBulletList([
        'Amazon Web Services (AWS): Cloud hosting, database, authentication (Cognito), and file storage',
        "Google Sign-In (optional): Social login authentication - subject to Google's privacy policy",
      ]),
      el('hr', { className: 'kw-divider kw-divider--full' }),
      el('section', {
        className: 'kw-callout kw-callout--error',
        children: [
          el('span', { className: 'kw-callout-icon', children: [createIcon('Delete', 'kw-icon--sm')] }),
          el('div', {
            className: 'kw-callout-body kw-stack kw-stack--sm',
            children: [
              el('h2', { className: 'kw-h5 kw-text-error', text: 'Your Data Deletion Rights' }),
              el('p', {
                className: 'kw-body1',
                text: 'You have the right to delete your account and all associated data at any time. This will permanently remove:',
              }),
              createBulletList([
                'Your account and login credentials',
                'All seller profiles you created',
                'All campaigns, orders, and customer data',
                'All reports and uploaded files (QR codes, etc.)',
                'All shares and invitations',
              ]),
              el('h6', { className: 'kw-h6', text: 'How to Delete Your Data' }),
              el('p', { className: 'kw-body1', text: 'Option 1: Self-Service (Recommended)' }),
              createBulletList([
                '1. Log in to your account',
                '2. Go to Settings (click your profile icon in the top right)',
                "3. Click 'Account Settings'",
                "4. Scroll to the bottom and click 'Delete My Account'",
                '5. Confirm the deletion (this action cannot be undone)',
              ]),
              el('p', { className: 'kw-body1', text: 'Option 2: Contact Us' }),
              el('p', { className: 'kw-mono kw-paper--outlined', text: PRIVACY_EMAIL }),
              el('p', {
                className: 'kw-body2 kw-text-error',
                text: 'Important: You must send the email from the email address registered to your account. We verify account deletion requests by email address only.',
              }),
            ],
          }),
        ],
      }),
      el('h6', { className: 'kw-h6', text: 'Contact Us' }),
      el('p', { className: 'kw-mono kw-paper--outlined', text: PRIVACY_EMAIL }),
      el('h6', { className: 'kw-h6', text: 'Changes to This Policy' }),
      el('p', {
        className: 'kw-body1',
        text: 'We may update this privacy policy from time to time. The "Last Updated" date at the top will reflect any changes. Continued use of the service after changes constitutes acceptance of the updated policy.',
      }),
      el('div', {
        className: 'kw-callout kw-callout--info',
        children: [
          el('div', {
            className: 'kw-callout-body',
            text: 'Volunteer Service: This application is provided as a free volunteer service to support Scouting America fundraising activities. While we strive to maintain the highest standards of data security and privacy, this service is provided "as is" without warranties.',
          }),
        ],
      }),
    ],
  });
  const card = el('article', {
    className: 'kw-card',
    children: [content],
  });
  return el('div', {
    className: 'kw-landing',
    children: [
      createLandingHeader(false),
      el('main', { className: 'kw-container kw-container--md', children: [card] }),
      createLandingFooter(),
    ],
  });
}

export function renderStoryPage(): HTMLElement {
  return el('div', {
    className: 'kw-landing',
    children: [
      createLandingHeader(false),
      el('main', {
        className: 'kw-container kw-container--md kw-stack kw-stack--lg',
        children: [
          el('div', {
            className: 'kw-text-center kw-stack kw-stack--sm',
            children: [
              el('span', { className: 'kw-overline', text: 'Our story' }),
              el('h1', { className: 'kw-h2 kw-story-title', text: 'The Story of KernelWorx' }),
              el('h6', {
                className: 'kw-subtitle1',
                text: 'Built because popcorn season felt harder than it had to be.',
              }),
            ],
          }),
          el('article', {
            className: 'kw-card',
            children: [
              el('div', {
                className: 'kw-card-content kw-stack',
                children: STORY_PARAGRAPHS.map((text) => el('p', { className: 'kw-body1', text })),
              }),
            ],
          }),
          el('div', {
            className: 'kw-row kw-row--center',
            children: [
              el('a', {
                className: 'kw-btn kw-btn--primary kw-btn--lg kw-story-sponsor-btn',
                attrs: { href: SPONSOR_URL, target: '_blank', rel: 'noopener noreferrer' },
                children: [createIcon('Favorite', 'kw-icon--sm'), 'Sponsor KernelWorx'],
              }),
            ],
          }),
        ],
      }),
      createLandingFooter(),
    ],
  });
}

export function renderAuthPage(mode: 'login' | 'signup' | 'forgot-password'): HTMLElement {
  const authForm = document.createElement('kw-auth-form');
  authForm.setAttribute('data-mode', mode);
  const cardClass = mode === 'signup' ? 'kw-card kw-auth-card kw-auth-card--wide' : 'kw-card kw-auth-card';
  return el('div', {
    className: 'kw-auth-page',
    children: [
      el('div', {
        className: cardClass,
        children: [
          el('div', {
            className: 'kw-card-content kw-card-content--auth',
            children: [authForm],
          }),
        ],
      }),
    ],
  });
}
