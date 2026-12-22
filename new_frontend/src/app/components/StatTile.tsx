import React from 'react';
import {
  Activity,
  AlertTriangle,
  Award,
  BarChart3,
  BookOpen,
  CheckCircle,
  Clock,
  FileText,
  Flame,
  HelpCircle,
  Library,
  Lightbulb,
  MessagesSquare,
  TrendingDown,
  TrendingUp,
  Users,
} from 'lucide-react';
import styles from './StatTile.module.css';

const ICONS = {
  Activity,
  AlertTriangle,
  Award,
  BarChart3,
  BookOpen,
  CheckCircle,
  Clock,
  FileText,
  Flame,
  HelpCircle,
  Library,
  Lightbulb,
  MessagesSquare,
  TrendingUp,
  Users,
};

export default function StatTile({ 
  iconName, 
  value, 
  label, 
  caption = undefined, 
  trend = undefined, 
  accent = 'primary',
  iconPosition = 'left', // 'left' or 'right'
  trendDirection = undefined,
}: {
  iconName: string;
  value: string | number;
  label: string;
  caption?: string;
  trend?: string;
  accent?: string;
  iconPosition?: string;
  /** Defaults to reading the sign of `trend` ("-12%" is down). */
  trendDirection?: 'up' | 'down';
}) {
  const Icon = ICONS[iconName as keyof typeof ICONS] || HelpCircle;
  const trendDown = trendDirection
    ? trendDirection === 'down'
    : /^\s*[-\u2212\u2013]/.test(trend ?? '');
  const TrendIcon = trendDown ? TrendingDown : TrendingUp;

  return (
    <div className={`${styles.statTile} ${styles[accent]}`}>
      {/* Optional faint background glow for some tiles (like streak) */}
      <div className={styles.glow} />
      
      <div className={`${styles.header} ${iconPosition === 'right' ? styles.headerReverse : ''}`}>
        <div className={styles.iconWrapper} aria-hidden="true">
          <Icon size={24} />
        </div>
        {caption && (
          <div className={styles.meta}>
            <span className={styles.caption}>{caption}</span>
          </div>
        )}
      </div>

      <div className={styles.body}>
        <div className={styles.value}>{value}</div>
        <div className={styles.label}>{label}</div>
      </div>

      {trend && (
        <div className={`${styles.trendRow} ${trendDown ? styles.trendDown : ''}`}>
          <TrendIcon size={14} className={styles.trendIcon} aria-hidden="true" />
          <span className={styles.trendText}>{trend}</span>
        </div>
      )}
    </div>
  );
}
