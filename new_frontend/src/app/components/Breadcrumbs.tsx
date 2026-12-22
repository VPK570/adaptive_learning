import React from 'react';
import Link from 'next/link';
import { ChevronRight } from 'lucide-react';
import styles from './Breadcrumbs.module.css';

export default function Breadcrumbs({ items }: { items: { label: string; href?: string }[] }) {
  // items: [{ label: 'Dashboard', href: '/dashboard' }, { label: 'My Courses' }]
  return (
    <nav className={styles.breadcrumbs} aria-label="Breadcrumb">
      <ol className={styles.breadcrumbList}>
        {items.map((item, index) => {
          const isLast = index === items.length - 1;
          return (
            <li key={index} className={styles.breadcrumbItem}>
              {item.href && !isLast ? (
                <Link href={item.href} className={styles.breadcrumbLink} title={item.label}>
                  {item.label}
                </Link>
              ) : (
                <span className={styles.breadcrumbCurrent} aria-current={isLast ? 'page' : undefined} title={item.label}>{item.label}</span>
              )}
              {!isLast && <ChevronRight className={styles.separator} size={16} aria-hidden="true" />}
            </li>
          );
        })}
      </ol>
    </nav>
  );
}
