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
  iconPosition = 'left' // 'left' or 'right'
}: {
  iconName: string;
  value: string | number;
  label: string;
  caption?: string;
  trend?: string;
  accent?: string;
  iconPosition?: string;
}) {
  const Icon = ICONS[iconName as keyof typeof ICONS] || HelpCircle;

  return (
    <div className={`${styles.statTile} ${styles[accent]}`}>
      {/* Optional faint background glow for some tiles (like streak) */}
      <div className={styles.glow} />
      
      <div className={`${styles.header} ${iconPosition === 'right' ? styles.headerReverse : ''}`}>
        <div className={styles.iconWrapper}>
          <Icon size={24} />
        </div>
        {(caption || trend) && (
          <div className={styles.meta}>
            {caption && <span className={styles.caption}>{caption}</span>}
          </div>
        )}
      </div>

      <div className={styles.body}>
        <div className={styles.value}>{value}</div>
        <div className={styles.label}>{label}</div>
      </div>

      {trend && (
        <div className={styles.trendRow}>
          <TrendingUp size={14} className={styles.trendIcon} />
          <span className={styles.trendText}>{trend}</span>
        </div>
      )}
    </div>
  );
}
