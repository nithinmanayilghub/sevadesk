// The landing page (/): sells SevaDesk to home-service owners and sends them to sign up.
// Look (2026-12-08 redesign, DESIGN.md "Landing"): cream paper panels and espresso bands, an
// Instrument Serif headline per section, real photos of Indian trade work (Unsplash License).
// Gestalt rules it follows:
// - Figure/ground: cream panels and dark espresso bands take turns, so each section stands apart.
//   "How it's built" sits on the darker muted paper, so it stands apart from the cream footer.
// - Common region: each group sits inside one rounded panel.
// - Proximity: small gaps inside a group, large gaps between groups.
// - Similarity: one pill style for every main action; green checks only mean "done".
// - Continuity: the three booking steps sit on one line, joined by a rule.
// - Closure: the big footer word is cut at the bottom edge; the eye completes it.
// A server component. Only the small client islands (DemoLinks) send JavaScript to the browser.
import Image from "next/image";
import Link from "next/link";
import {
  Activity,
  ArrowUpRight,
  CalendarCheck,
  Check,
  FlaskConical,
  Flame,
  IndianRupee,
  ListChecks,
  MessageCircle,
  Snowflake,
  Wrench,
  Zap,
} from "lucide-react";
import { cn } from "@/lib/utils";
import { DemoLinks } from "./DemoLinks";
import { PILL, PILL_INVERTED, PILL_SOLID, PILL_TILE } from "./pill";
import { Reveal } from "./Reveal";
import "./landing.css"; // landing-only motion: never in the Chat Page's shared stylesheet

const PHOTO = "/images/landing";
export const GITHUB_URL = "https://github.com/nithinmanayilghub/sevadesk";

export function LandingPage() {
  return (
    <div className="mx-auto flex w-full max-w-[1400px] flex-col gap-3 p-3 sm:gap-4 sm:p-4">
      <Hero />
      {/* Each section below the hero fades in once, when it first scrolls into view. */}
      <Reveal>
        <HowItWorks />
      </Reveal>
      <Reveal>
        <Trades />
      </Reveal>
      <Reveal>
        <YourTeam />
      </Reveal>
      <Reveal>
        <HowItsBuilt />
      </Reveal>
      {/* The footer does not fade in: it is the page's fixed closing frame, like the nav. */}
      <Footer />
    </div>
  );
}

// ---------------------------------------------------------------- small shared parts

/** The logo: a serif word mark with an ember dot (as the reference's "FIXORA."). */
function Logo({ className }: { className?: string }) {
  return (
    <span className={cn("font-heading text-2xl tracking-tight", className)}>
      SevaDesk<span className="text-ember">.</span>
    </span>
  );
}

/** The one main-action style (pill.ts): an espresso pill with an ember icon tile. */
function StartFree({ label = "Start free", inverted = false }: { label?: string; inverted?: boolean }) {
  return (
    <Link href="/signup" className={cn(PILL, inverted ? PILL_INVERTED : PILL_SOLID)}>
      <span className={PILL_TILE}>
        <Zap aria-hidden className="size-4" />
      </span>
      {label}
    </Link>
  );
}

/** A small rounded label above a headline ("Smart Care Solutions" in the reference). */
function Eyebrow({ children, dark = false }: { children: React.ReactNode; dark?: boolean }) {
  return (
    <p
      className={cn(
        "w-fit rounded-full px-3 py-1 text-xs font-semibold",
        dark ? "bg-white/10 text-section-foreground" : "bg-muted text-muted-foreground",
      )}
    >
      {children}
    </p>
  );
}

/** A photo that fills its box. The box sets the shape; sizes tells the browser which width to fetch. */
function Photo({
  src,
  alt,
  sizes,
  className,
  eager = false,
}: {
  src: string;
  alt: string;
  sizes: string;
  className?: string;
  eager?: boolean;
}) {
  return (
    <div className={cn("relative overflow-hidden rounded-lg bg-muted", className)}>
      <Image
        src={`${PHOTO}/${src}`}
        alt={alt}
        fill
        sizes={sizes}
        className="object-cover"
        {...(eager ? { fetchPriority: "high" as const, loading: "eager" as const } : {})}
      />
    </div>
  );
}

// ---------------------------------------------------------------- 1. hero (cream panel)

function Hero() {
  return (
    <section aria-labelledby="hero-title" className="rounded-section bg-card px-5 pt-5 pb-8 sm:px-10 sm:pb-12">
      <nav aria-label="Main" className="flex items-center justify-between gap-4 border-b border-border pb-5">
        <Logo />
        <ul className="hidden items-center gap-8 text-sm md:flex">
          <li>
            <a href="#how" className="hover:text-ember-text">
              How it works
            </a>
          </li>
          <li>
            <a href="#trades" className="hover:text-ember-text">
              Trades
            </a>
          </li>
          <li>
            <a href="#team" className="hover:text-ember-text">
              Your team
            </a>
          </li>
        </ul>
        <div className="flex items-center gap-2">
          <Link href="/login" className="inline-flex min-h-tap items-center px-3 text-sm font-medium hover:text-ember-text">
            Log in
          </Link>
          <Link
            href="/signup"
            className="hidden min-h-tap items-center gap-1 rounded-md bg-primary px-4 text-sm font-semibold text-primary-foreground sm:inline-flex"
          >
            Get started <ArrowUpRight aria-hidden className="size-4" />
          </Link>
        </div>
      </nav>

      <div className="mt-10 grid gap-8 lg:mt-14 lg:grid-cols-[1.25fr_1fr] lg:items-end">
        <div className="flex flex-col gap-8">
          <h1
            id="hero-title"
            className="landing-rise text-[clamp(3rem,7.5vw,6.5rem)] leading-[0.95] tracking-[-0.02em] text-balance"
          >
            Every enquiry answered. Every job booked.
          </h1>
          <div className="landing-rise landing-rise-2 flex flex-wrap items-center gap-x-6 gap-y-4">
            <StartFree />
            <p className="max-w-xs text-sm text-muted-foreground">
              An AI front desk for AC, plumbing and electrical teams. It replies in seconds, even at 2 am.
            </p>
          </div>
        </div>

        {/* Proximity: the two photos, the chat preview and the 24/7 card form one group.
            The hero entrance: headline, then the text row, then this group (landing.css). */}
        <div className="landing-rise landing-rise-3 grid grid-cols-[1.1fr_1fr] gap-3">
          {/* Conceptual model (Don Norman): a home's AC, the chat about it, and the booking,
              in one picture. The chat preview sits on the photo's bottom edge. */}
          <div className="relative row-span-2">
            <Photo
              src="living-room-split-ac.jpg"
              alt="A bright living room with a split air conditioner on the wall above a TV unit"
              sizes="(min-width: 1024px) 26vw, 50vw"
              className="h-full min-h-72 aspect-[3/4]"
              eager
            />
            <div className="absolute inset-x-2 bottom-2">
              <HeroChatPreview />
            </div>
          </div>
          <div className="flex flex-col justify-center gap-1 rounded-lg bg-muted p-4">
            <p className="font-heading text-5xl leading-none">
              24/7<span className="align-super text-2xl text-ember">*</span>
            </p>
            <p className="mt-2 text-sm font-semibold">Never miss a chat</p>
            <p className="text-xs text-muted-foreground">*Your front desk replies while you are on a job.</p>
          </div>
          <Photo
            src="technician-at-wall.jpg"
            alt="A technician works on a room wall with a screwdriver, fitting a device"
            sizes="(min-width: 1024px) 20vw, 45vw"
            className="aspect-[4/3]"
          />
        </div>
      </div>
    </section>
  );
}

/** The product in three lines, built in HTML (Story 8.3). It sits on the hero's living-room
 * photo. Conceptual model (Don Norman): a customer asks, gets a price, and is booked, at a glance. */
function HeroChatPreview() {
  return (
    <figure aria-label="Chat preview" className="flex flex-col gap-2 rounded-lg bg-card/95 p-3 text-xs shadow-lg">
      <p className="max-w-[90%] self-end rounded-xl rounded-br-sm bg-primary px-2.5 py-1.5 text-primary-foreground">
        AC not cooling
      </p>
      <p className="max-w-[90%] rounded-xl rounded-bl-sm bg-muted px-2.5 py-1.5">₹499 · Today 4:30 pm</p>
      <p className="flex items-center gap-1.5 font-semibold text-brand">
        <Check aria-hidden className="size-4" /> Booked
      </p>
    </figure>
  );
}

// ---------------------------------------------------------------- 2. how it works (espresso band)

const STEPS = [
  { icon: MessageCircle, title: "The customer taps your chat link", body: "From your Google profile, a sticker on the van, or a shared message." },
  { icon: IndianRupee, title: "SevaDesk asks and quotes", body: "It collects the address and the problem, then shows your fixed price." },
  { icon: CalendarCheck, title: "They pick a time. You confirm.", body: "Only truly free times are offered, so two jobs never clash." },
];

function HowItWorks() {
  return (
    <section
      id="how"
      aria-labelledby="how-title"
      className="grid gap-10 rounded-section bg-section px-5 py-12 text-section-foreground sm:px-10 lg:grid-cols-[1fr_1.6fr_1fr] lg:py-16"
    >
      <div className="flex flex-col gap-4">
        <Photo
          src="customer-at-home.jpg"
          alt="A woman in a pink sari sits at home and types a message on her phone"
          sizes="(min-width: 1024px) 22vw, 90vw"
          className="aspect-[4/5] [&_img]:object-[center_65%]"
        />
        <p className="font-heading text-2xl leading-tight">Your customers message you from home, any time of day.</p>
      </div>

      <div className="flex flex-col items-center gap-8 text-center">
        <Eyebrow dark>How a booking happens</Eyebrow>
        <h2 id="how-title" className="text-[clamp(2.5rem,5vw,4.25rem)] leading-[1] text-balance">
          One chat link. The whole booking, done.
        </h2>
        {/* Continuity: one line of steps, joined by a rule behind the numbers. */}
        <ol aria-label="How a booking happens" className="relative grid w-full gap-6 text-left sm:grid-cols-3">
          <span aria-hidden className="absolute top-5 right-8 left-8 hidden h-px bg-white/20 sm:block" />
          {STEPS.map(({ icon: Icon, title, body }) => (
            <li key={title} className="relative flex flex-col gap-2">
              <span className="grid size-10 place-items-center rounded-full bg-ember text-ember-foreground">
                <Icon aria-hidden className="size-5" />
              </span>
              <p className="font-semibold">{title}</p>
              <p className="text-sm text-section-muted">{body}</p>
            </li>
          ))}
        </ol>
      </div>

      <ExampleChat />
    </section>
  );
}

/** A picture of the product, built in HTML: the chat a customer sees, with a price and time chip. */
function ExampleChat() {
  return (
    <figure className="flex flex-col gap-3 self-end rounded-lg bg-card p-4 text-card-foreground">
      <figcaption className="text-xs font-semibold text-muted-foreground uppercase">Example chat</figcaption>
      <p className="max-w-[85%] self-end rounded-xl rounded-br-sm bg-primary px-3 py-2 text-sm text-primary-foreground">
        AC is not cooling. Can someone come today?
      </p>
      <p className="max-w-[85%] rounded-xl rounded-bl-sm bg-muted px-3 py-2 text-sm">
        Sorry about that! AC service is ₹499. Tap Accept to see free times.
      </p>
      <div className="flex flex-wrap gap-2 text-xs font-semibold">
        <span className="rounded-full border border-input px-3 py-1.5">Accept ₹499</span>
        <span className="rounded-full border border-input px-3 py-1.5">Today 4:30 pm</span>
      </div>
      <p className="flex items-center gap-2 text-xs font-semibold text-brand">
        <Check aria-hidden className="size-4" /> Booking confirmed by your team
      </p>
    </figure>
  );
}

// ---------------------------------------------------------------- 3. trades (cream bento)

function Trades() {
  return (
    <section id="trades" aria-labelledby="trades-title" className="rounded-section bg-card px-5 py-12 sm:px-10 lg:py-16">
      <div className="grid gap-6 lg:grid-cols-[1fr_1.4fr] lg:items-end">
        <h2 id="trades-title" className="text-[clamp(2.5rem,5vw,4.5rem)] leading-[1] text-balance">
          Made for the trades that keep homes running
        </h2>
        <p className="max-w-md text-muted-foreground lg:justify-self-end">
          AC, plumbing, electrical or appliance work: set your services and fixed prices once. SevaDesk quotes them the same way, every time, in English or Hindi.
        </p>
      </div>

      {/* Common region + similarity: every trade is one card of the same shape. */}
      <ul className="mt-10 grid gap-3 sm:grid-cols-3">
        <TradeCard icon={Snowflake} name="AC repair & service" photo="ac-units.jpg" alt="Two split AC outdoor units mounted on a grey wall" />
        <TradeCard icon={Wrench} name="Plumbing" photo="plumber-bathroom.jpg" alt="A plumber with a blue toolbox fixes the pipes behind a bathroom wall" />
        <TradeCard icon={Flame} name="Geysers & appliances" photo="geyser-repair.jpg" alt="A technician's hands tighten the pipe fittings under a water heater" />
      </ul>
    </section>
  );
}

function TradeCard({
  icon: Icon,
  name,
  photo,
  alt,
}: {
  icon: typeof Zap;
  name: string;
  photo: string;
  alt: string;
}) {
  return (
    <li className="flex flex-col gap-3 rounded-lg bg-muted p-3">
      <Photo src={photo} alt={alt} sizes="(min-width: 640px) 30vw, 90vw" className="aspect-[4/3]" />
      <p className="flex items-center gap-2 px-1 pb-1 font-heading text-2xl">
        <span className="grid size-8 place-items-center rounded-sm bg-ember text-ember-foreground">
          <Icon aria-hidden className="size-4" />
        </span>
        {name}
      </p>
    </li>
  );
}

// ---------------------------------------------------------------- 4. your team (espresso band)

const PROMISES = [
  "A person takes over any chat with one tap",
  "Nothing is booked until your team confirms it",
  "Every request lands on one shared calendar",
];

function YourTeam() {
  return (
    <section
      id="team"
      aria-labelledby="team-title"
      className="grid gap-10 rounded-section bg-section px-5 py-12 text-section-foreground sm:px-10 lg:grid-cols-[1fr_1.3fr] lg:items-center lg:py-16"
    >
      <Photo
        src="plumber-sink.jpg"
        alt="A plumber smiles as he reaches under a kitchen sink to tighten a drain pipe"
        sizes="(min-width: 1024px) 40vw, 90vw"
        className="aspect-[3/2]"
      />
      <div className="flex flex-col gap-6">
        <Eyebrow dark>Your team stays in charge</Eyebrow>
        <h2 id="team-title" className="text-[clamp(2.5rem,5vw,4.25rem)] leading-[1] text-balance">
          The AI handles the chat. You handle the work.
        </h2>
        {/* Similarity: a green check means "done" here, as it does inside the app. */}
        <ul className="flex flex-col divide-y divide-white/15 border-y border-white/15">
          {PROMISES.map((promise) => (
            <li key={promise} className="flex items-center justify-between gap-4 py-4">
              <span>{promise}</span>
              <span className="grid size-6 shrink-0 place-items-center rounded-full bg-brand text-brand-foreground">
                <Check aria-hidden className="size-4" />
              </span>
            </li>
          ))}
        </ul>
        <StartFree label="Set up in 5 minutes" inverted />
      </div>
    </section>
  );
}

// ---------------------------------------------------------------- 5. how it's built (muted panel)

// Story 8.3 (FR-31): for recruiters. How the project is built, a live demo, and the code.
const BUILT = [
  { icon: ListChecks, title: "Tests", body: "Strict TDD. pytest and vitest run on every pull request." },
  { icon: FlaskConical, title: "Evals", body: "AI replies are graded by evals before they can merge." },
  { icon: Activity, title: "Tracing and AWS deploy", body: "Every request is traced with OpenTelemetry. Built to deploy on AWS." },
];

function HowItsBuilt() {
  return (
    <section id="built" aria-labelledby="built-title" className="rounded-section bg-muted px-5 py-12 sm:px-10 lg:py-16">
      <div className="grid gap-8 lg:grid-cols-[1fr_1.4fr] lg:items-end">
        <div className="flex flex-col gap-4">
          <Eyebrow>How it&apos;s built</Eyebrow>
          <h2 id="built-title" className="text-[clamp(2.5rem,5vw,4.5rem)] leading-[1] text-balance">
            Built like a real product.
          </h2>
        </div>
        {/* Mapping: each control says exactly where it goes. */}
        <div className="flex flex-col gap-4 lg:justify-self-end">
          <DemoLinks />
          <a
            href={GITHUB_URL}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex min-h-tap w-fit items-center gap-1 text-sm font-semibold hover:text-ember-text"
          >
            View the code on GitHub <span className="sr-only">(opens in a new tab)</span>
            <ArrowUpRight aria-hidden className="size-4" />
          </a>
        </div>
      </div>

      <ul className="mt-10 grid gap-3 sm:grid-cols-3">
        {BUILT.map(({ icon: Icon, title, body }) => (
          <li key={title} className="flex flex-col gap-2 rounded-lg bg-card p-5">
            <span className="grid size-8 place-items-center rounded-sm bg-ember text-ember-foreground">
              <Icon aria-hidden className="size-4" />
            </span>
            <p className="font-heading text-2xl">{title}</p>
            <p className="text-sm text-muted-foreground">{body}</p>
          </li>
        ))}
      </ul>
    </section>
  );
}

// ---------------------------------------------------------------- 6. footer (cream panel)

function Footer() {
  return (
    <footer className="relative overflow-hidden rounded-section bg-card px-5 pt-12 sm:px-10">
      <div className="grid gap-10 sm:grid-cols-[1.5fr_1fr_1fr]">
        <div className="flex flex-col gap-3">
          <Logo className="text-4xl" />
          <p className="max-w-xs text-sm text-muted-foreground">
            The AI front desk for Indian home-service businesses.
          </p>
        </div>
        <FooterLinks
          title="Product"
          links={[
            ["How it works", "#how"],
            ["Trades", "#trades"],
            ["Your team", "#team"],
          ]}
        />
        <FooterLinks
          title="Account"
          links={[
            ["Start free", "/signup"],
            ["Log in", "/login"],
          ]}
        />
      </div>
      <div className="mt-10 border-t border-border" />
      {/* Closure: the giant word is cut at the bottom; the eye fills in the rest. */}
      <p
        aria-hidden
        className="pointer-events-none -mb-[0.32em] text-center font-heading text-[clamp(4rem,18vw,16rem)] leading-none whitespace-nowrap text-muted-foreground/15 select-none"
      >
        SEVADESK
      </p>
    </footer>
  );
}

function FooterLinks({ title, links }: { title: string; links: [string, string][] }) {
  return (
    <div className="flex flex-col gap-3">
      <p className="font-heading text-xl">{title}</p>
      <ul className="flex flex-col divide-y divide-border text-sm">
        {links.map(([label, href]) => (
          <li key={label}>
            <Link href={href} className="flex min-h-tap items-center justify-between hover:text-ember-text">
              {label} <ArrowUpRight aria-hidden className="size-4" />
            </Link>
          </li>
        ))}
      </ul>
    </div>
  );
}
