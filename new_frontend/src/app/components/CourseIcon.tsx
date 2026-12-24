import React, { useId } from 'react';
import {
  Atom, BookOpen, Brain, Building2, Calculator, ChartLine, CircuitBoard, Code, Cog, Coins, Cpu, Database, Dna, FlaskConical,
  Globe, HeartPulse, Languages, Leaf, Music, Palette, Scale, Sigma,
} from 'lucide-react';
import fieldStyles from './FormField.module.css';
import styles from './CourseIcon.module.css';

// Keys are what the course stores: at most 10 characters (schemas.CourseCreate.icon).
const ICONS = {
  book: [BookOpen, 'General'],
  calculator: [Calculator, 'Arithmetic'],
  sigma: [Sigma, 'Mathematics'],
  chart: [ChartLine, 'Statistics'],
  atom: [Atom, 'Physics'],
  flask: [FlaskConical, 'Chemistry'],
  dna: [Dna, 'Biology'],
  leaf: [Leaf, 'Environment'],
  health: [HeartPulse, 'Medicine'],
  brain: [Brain, 'Psychology and AI'],
  code: [Code, 'Programming'],
  database: [Database, 'Databases'],
  cpu: [Cpu, 'Computer hardware'],
  circuit: [CircuitBoard, 'Electronics'],
  cog: [Cog, 'Mechanical engineering'],
  building: [Building2, 'Civil engineering'],
  globe: [Globe, 'Geography'],
  languages: [Languages, 'Languages'],
  scale: [Scale, 'Law'],
  coins: [Coins, 'Economics'],
  palette: [Palette, 'Art and design'],
  music: [Music, 'Music'],
} as const;

type IconKey = keyof typeof ICONS;
const isKey = (icon?: string | null): icon is IconKey => !!icon && Object.hasOwn(ICONS, icon);

/** What the API stores when nobody chose an icon. */
const UNCHOSEN = '📚';

/** A course's icon, sized by the text around it. Emoji set through the API are shown as they are. */
export function CourseIcon({ icon, className }: { icon?: string | null; className?: string }) {
  if (icon && icon !== UNCHOSEN && /\p{Extended_Pictographic}/u.test(icon)) {
    return <span className={className} aria-hidden="true">{icon}</span>;
  }
  const [Icon] = ICONS[isKey(icon) ? icon : 'book'];
  return <Icon size="1em" className={className} aria-hidden="true" />;
}

export function CourseIconPicker({ value, onChange }: { value?: string | null; onChange: (icon: string) => void }) {
  const name = useId();
  const chosen = isKey(value) ? value : !value || value === UNCHOSEN ? 'book' : null;
  return (
    <fieldset className={styles.picker}>
      <legend className={fieldStyles.label}>Icon</legend>
      <div>
        {(Object.keys(ICONS) as IconKey[]).map(key => {
          const [Icon, label] = ICONS[key];
          return (
            <label key={key} title={label}>
              <input type="radio" name={name} value={key} checked={chosen === key} onChange={() => onChange(key)} aria-label={label} />
              <span><Icon size={20} aria-hidden="true" /></span>
            </label>
          );
        })}
      </div>
    </fieldset>
  );
}
