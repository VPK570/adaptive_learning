"use client";

import React, { useState } from 'react';
import Link from 'next/link';
import AppShell from '@/app/components/AppShell';
import StatTile from '@/app/components/StatTile';
import CourseCard from '@/app/components/CourseCard';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { coursesApi } from '@/lib/api/courses';
import type { Course } from '@/lib/api/types';
import AddCourseModal from './AddCourseModal';
import EditCourseModal from './EditCourseModal';
import DeleteCourseDialog from './DeleteCourseDialog';
import { Plus, Wand2 } from 'lucide-react';
import styles from './Faculty.module.css';

export default function FacultyDashboard() {
  const [showAddModal, setShowAddModal] = useState(false);
  const [editing, setEditing] = useState<Course | null>(null);
  const [deleting, setDeleting] = useState<Course | null>(null);
  const queryClient = useQueryClient();

  const { data: courses = [], isLoading, isError, isFetching, refetch } = useQuery({
    queryKey: ['courses', 'faculty'],
    queryFn: ({ signal }) => coursesApi.list(signal),
    staleTime: 30_000,
  });

  const courseCards = courses.map(c => ({
    code: c.course_code,
    title: c.course_name,
    students: c.student_count ?? 0,
    docCount: c.doc_count ?? 0,
  }));

  // student_count is per-course enrollments; summing counts a student once per course,
  // so label the tile as enrollments rather than distinct students.
  const totalEnrollments = courses.reduce((s, c) => s + (c.student_count || 0), 0);
  const totalQueries = courses.reduce((s, c) => s + (c.total_queries || 0), 0);
  const avgEngagement = courses.length ? Math.round(totalQueries / courses.length) : 0;

  return (
    <AppShell
      navRole="faculty"
      activeNavKey="dashboard"
    >
      <div className={styles.container}>
        <header className={styles.header}>
          <div className={styles.welcomeBlock}>
            <h1 className={styles.greeting}>Faculty Dashboard</h1>
            <p className={styles.subtitle}>Overview of your courses and materials.</p>
          </div>
          <div className={styles.headerActions}>
            {courses.length > 0 && (
              <Link href="/faculty/generate" className={styles.secondaryBtn}>
                <Wand2 size={18} />
                Generate Paper
              </Link>
            )}
            <button type="button" className={styles.addBtn} onClick={() => setShowAddModal(true)}>
              <Plus size={18} />
              Add Course
            </button>
          </div>
        </header>

        <section className={styles.statsRow}>
          <StatTile iconName="Users" value={isLoading ? '—' : String(totalEnrollments)} label="Enrollments" accent="primary" />
          <StatTile iconName="BookOpen" value={isLoading ? '—' : String(courses.length)} label="Courses" accent="secondary" />
          <StatTile iconName="Activity" value={isLoading ? '—' : String(avgEngagement)} label="Student questions / course" accent="tertiary" />
        </section>

        <section className={styles.coursesSection}>
          <h2 className={styles.sectionTitle}>Your Courses</h2>
          {isLoading ? (
            <div className={styles.courseGrid} aria-busy="true">
              {[1,2,3].map(i => <div key={i} className={styles.skeletonCard} />)}
            </div>
          ) : isError ? (
            <div className={styles.emptyBox} role="alert">
              <p className={styles.emptyTitle}>Couldn&apos;t load your courses.</p>
              <button type="button" className={styles.secondaryBtn} onClick={() => refetch()} disabled={isFetching}>
                {isFetching ? 'Retrying…' : 'Try again'}
              </button>
            </div>
          ) : courseCards.length === 0 ? (
            <div className={styles.emptyBox}>
              <p className={styles.emptyTitle}>You don&apos;t have any courses yet.</p>
              <p className={styles.emptyText}>
                Create a course, then upload its syllabus and materials so students can start learning.
              </p>
              <button type="button" className={styles.addBtn} onClick={() => setShowAddModal(true)}>
                <Plus size={18} />
                Create your first course
              </button>
            </div>
          ) : (
            <div className={styles.courseGrid}>
              {courseCards.map(course => (
                <CourseCard
                  key={course.code}
                  course={course}
                  variant="faculty"
                  onEdit={() => setEditing(courses.find(c => c.course_code === course.code) ?? null)}
                  onDelete={() => setDeleting(courses.find(c => c.course_code === course.code) ?? null)}
                />
              ))}
            </div>
          )}
        </section>
      </div>

      <AddCourseModal
        isOpen={showAddModal}
        onClose={() => setShowAddModal(false)}
        onSuccess={() => queryClient.invalidateQueries({ queryKey: ['courses'] })}
      />
      {editing && (
        <EditCourseModal
          course={editing}
          onClose={() => setEditing(null)}
          onSaved={() => queryClient.invalidateQueries({ queryKey: ['courses'] })}
        />
      )}
      <DeleteCourseDialog
        course={deleting}
        onClose={() => setDeleting(null)}
        onDeleted={code => {
          setDeleting(null);
          queryClient.setQueryData<Course[]>(['courses', 'faculty'], old => old?.filter(c => c.course_code !== code));
          void queryClient.invalidateQueries({ queryKey: ['courses'] });
        }}
      />
    </AppShell>
  );
}
