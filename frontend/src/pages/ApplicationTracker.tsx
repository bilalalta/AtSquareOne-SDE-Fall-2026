import { lazy, Suspense, useEffect, useMemo, useState, type FormEvent } from 'react';
import { Link } from 'react-router-dom';
import {
    getAllApplications,
    updateApplication,
    type Application,
} from '../api/applications';
import ApplicationCreateDialog from '../components/ApplicationCreateDialog';
import ApplicationArchiveDialog from '../components/ApplicationArchiveDialog';
import ApplicationDeleteDialog from '../components/ApplicationDeleteDialog';
import ApplicationDetailsDialog from '../components/ApplicationDetailsDialog';
import ApplicationEditDialog from '../components/ApplicationEditDialog';
import ApplicationKanbanBoard from '../components/ApplicationKanbanBoard';
import { DEFAULT_ANALYTICS_FILTERS } from '../api/applicationAnalytics';
import {
    APPLICATION_STATUSES,
    APPLICATION_STATUS_LABELS,
    type ApplicationStatus,
} from '../constants/applicationStatuses';
import './ApplicationTracker.css';

const ApplicationAnalytics = lazy(() => import('../components/ApplicationAnalytics'));

const OVERVIEW_STATUSES = APPLICATION_STATUSES.slice(0, 4);

const APPLICATIONS_PER_PAGE = 5;
const VIEW_STORAGE_KEY = 'squareone.applicationTracker.view';

type TrackerView = 'kanban' | 'list' | 'analytics';

function getInitialView(): Exclude<TrackerView, 'analytics'> {
    return window.localStorage.getItem(VIEW_STORAGE_KEY) === 'list'
        ? 'list'
        : 'kanban';
}

function formatDate(value: string | null): string {
    if (!value) {
        return 'Not yet applied';
    }

    const date = /^\d{4}-\d{2}-\d{2}$/.test(value)
        ? new Date(`${value}T00:00:00`)
        : new Date(value);

    if (Number.isNaN(date.getTime())) {
        return 'Date unavailable';
    }

    return new Intl.DateTimeFormat(undefined, {
        month: 'short',
        day: 'numeric',
        year: 'numeric',
    }).format(date);
}

function ApplicationStatusBadge({ status }: { status: ApplicationStatus }) {
    return (
        <span className={`application-status application-status--${status}`}>
            {APPLICATION_STATUS_LABELS[status]}
        </span>
    );
}

function ApplicationTracker() {
    const [applications, setApplications] = useState<Application[]>([]);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState<string | null>(null);
    const [searchInput, setSearchInput] = useState('');
    const [appliedSearch, setAppliedSearch] = useState('');
    const [statusFilter, setStatusFilter] = useState<'all' | ApplicationStatus>(
        'all',
    );
    const [archiveFilter, setArchiveFilter] = useState<'active' | 'archived' | 'all'>(
        'active',
    );
    const [currentPage, setCurrentPage] = useState(1);
    const [retryKey, setRetryKey] = useState(0);
    const [editingApplication, setEditingApplication] = useState<Application | null>(null);
    const [deletingApplication, setDeletingApplication] = useState<Application | null>(null);
    const [creatingApplication, setCreatingApplication] = useState(false);
    const [viewingApplication, setViewingApplication] = useState<Application | null>(null);
    const [changingArchiveApplication, setChangingArchiveApplication] = useState<Application | null>(null);
    const [resumeDetailsApplication, setResumeDetailsApplication] = useState<Application | null>(null);
    const [operationMessage, setOperationMessage] = useState<string | null>(null);
    const [preferredView, setPreferredView] = useState(getInitialView);
    const [analyticsOpen, setAnalyticsOpen] = useState(false);
    const [analyticsFilters, setAnalyticsFilters] = useState(DEFAULT_ANALYTICS_FILTERS);
    const [analyticsRevision, setAnalyticsRevision] = useState(0);
    const view = analyticsOpen ? 'analytics' : preferredView;

    useEffect(() => {
        window.localStorage.setItem(VIEW_STORAGE_KEY, preferredView);
    }, [preferredView]);

    function setView(next: TrackerView) {
        setAnalyticsOpen(next === 'analytics');
        if (next !== 'analytics') setPreferredView(next);
    }

    useEffect(() => {
        let active = true;

        async function fetchApplications() {
            setLoading(true);
            setError(null);
            try {
                const data = await getAllApplications({ archive_state: archiveFilter });

                if (active) {
                    setApplications(data);
                }
            } catch (err) {
                if (active) {
                    setError('Failed to load applications.');
                    console.error(err);
                }
            } finally {
                if (active) {
                    setLoading(false);
                }
            }
        }

        fetchApplications();

        return () => {
            active = false;
        };
    }, [archiveFilter, retryKey]);

    const statusCounts = useMemo(() => {
        const counts = Object.fromEntries(
            APPLICATION_STATUSES.map(({ value }) => [value, 0]),
        ) as Record<ApplicationStatus, number>;

        applications.forEach((application) => {
            counts[application.status] += 1;
        });

        return counts;
    }, [applications]);

    const searchFilteredApplications = useMemo(() => {
        const normalizedSearch = appliedSearch.toLocaleLowerCase();

        return applications.filter((application) => {
            const searchableText = `${application.job_title} ${application.company}`
                .toLocaleLowerCase();
            return searchableText.includes(normalizedSearch);
        });
    }, [applications, appliedSearch]);

    const filteredApplications = useMemo(() =>
        searchFilteredApplications.filter((application) =>
            statusFilter === 'all' || application.status === statusFilter
        ),
    [searchFilteredApplications, statusFilter]);

    const totalPages = Math.ceil(
        filteredApplications.length / APPLICATIONS_PER_PAGE,
    );
    const activePage = Math.min(currentPage, Math.max(1, totalPages));
    const visibleApplications = filteredApplications.slice(
        (activePage - 1) * APPLICATIONS_PER_PAGE,
        activePage * APPLICATIONS_PER_PAGE,
    );
    const visiblePageNumbers = Array.from(
        { length: Math.min(totalPages, 5) },
        (_, index) => {
            const firstVisiblePage = Math.max(
                1,
                Math.min(activePage - 2, totalPages - 4),
            );
            return firstVisiblePage + index;
        },
    );
    const hasActiveFilters = Boolean(
        appliedSearch
        || (view === 'list' && statusFilter !== 'all')
        || archiveFilter !== 'active',
    );

    function handleSearch(event: FormEvent<HTMLFormElement>) {
        event.preventDefault();
        setAppliedSearch(searchInput.trim());
        setCurrentPage(1);
    }

    function clearFilters() {
        setSearchInput('');
        setAppliedSearch('');
        setStatusFilter('all');
        setArchiveFilter('active');
        setCurrentPage(1);
    }

    function retryLoadingApplications() {
        setLoading(true);
        setError(null);
        setRetryKey((value) => value + 1);
    }

    function handleApplicationUpdated(updatedApplication: Application) {
        setApplications((currentApplications) =>
            currentApplications.map((application) =>
                application.id === updatedApplication.id ? updatedApplication : application,
            ),
        );
        setEditingApplication(null);
        if (resumeDetailsApplication?.id === updatedApplication.id) {
            setViewingApplication(updatedApplication);
            setResumeDetailsApplication(null);
        }
        setOperationMessage(`${updatedApplication.job_title} was updated successfully.`);
    }

    function handleApplicationCreated(createdApplication: Application) {
        setAnalyticsRevision((revision) => revision + 1);
        setApplications((currentApplications) => [
            createdApplication,
            ...currentApplications,
        ]);
        setCreatingApplication(false);
        setArchiveFilter('active');
        setCurrentPage(1);
        setOperationMessage(
            `${createdApplication.job_title} was added to your tracker.`,
        );
    }

    function handleApplicationMissing(id: number) {
        setApplications((currentApplications) =>
            currentApplications.filter((application) => application.id !== id),
        );
        setEditingApplication(null);
        setViewingApplication(null);
        setResumeDetailsApplication(null);
        setOperationMessage('That application no longer exists. The tracker has been refreshed.');
    }

    function handleApplicationDeleted(id: number, alreadyMissing: boolean) {
        const removedApplication = applications.find((application) => application.id === id);
        setApplications((currentApplications) =>
            currentApplications.filter((application) => application.id !== id),
        );
        setDeletingApplication(null);
        setViewingApplication(null);
        setResumeDetailsApplication(null);
        setOperationMessage(
            alreadyMissing
                ? 'That application was already removed. The tracker has been refreshed.'
                : `${removedApplication?.job_title ?? 'The application'} was removed successfully.`,
        );
    }

    function handleArchiveUpdated(updatedApplication: Application) {
        setApplications((currentApplications) => {
            if (archiveFilter === 'all') {
                return currentApplications.map((application) =>
                    application.id === updatedApplication.id
                        ? updatedApplication
                        : application,
                );
            }
            const belongsInCurrentView = archiveFilter === 'active'
                ? !updatedApplication.archived_at
                : Boolean(updatedApplication.archived_at);
            if (!belongsInCurrentView) {
                return currentApplications.filter(
                    (application) => application.id !== updatedApplication.id,
                );
            }
            const alreadyPresent = currentApplications.some(
                (application) => application.id === updatedApplication.id,
            );
            return alreadyPresent
                ? currentApplications.map((application) =>
                    application.id === updatedApplication.id
                        ? updatedApplication
                        : application,
                )
                : [updatedApplication, ...currentApplications];
        });
        setChangingArchiveApplication(null);
        if (resumeDetailsApplication?.id === updatedApplication.id) {
            setViewingApplication(updatedApplication);
            setResumeDetailsApplication(null);
        }
        setCurrentPage(1);
        setOperationMessage(
            `${updatedApplication.job_title} was ${updatedApplication.archived_at ? 'archived' : 'restored'} successfully.`,
        );
    }

    function resumeDetailsAfterCancel() {
        if (resumeDetailsApplication) {
            setViewingApplication(resumeDetailsApplication);
            setResumeDetailsApplication(null);
        }
    }

    function openManagementFromDetails(
        application: Application,
        action: 'edit' | 'archive' | 'delete',
    ) {
        setViewingApplication(null);
        setResumeDetailsApplication(application);
        if (action === 'edit') setEditingApplication(application);
        if (action === 'archive') setChangingArchiveApplication(application);
        if (action === 'delete') setDeletingApplication(application);
    }

    async function handleBoardStatusChange(
        application: Application,
        status: ApplicationStatus,
    ) {
        if (application.status === status) return;
        const optimisticApplication = { ...application, status };
        setApplications((currentApplications) => currentApplications.map((item) =>
            item.id === application.id ? optimisticApplication : item
        ));
        try {
            const updatedApplication = await updateApplication(application.id, { status });
            setApplications((currentApplications) => currentApplications.map((item) =>
                item.id === application.id ? updatedApplication : item
            ));
            setOperationMessage(
                `${updatedApplication.job_title} moved to ${APPLICATION_STATUS_LABELS[status]}.`,
            );
        } catch (error) {
            setApplications((currentApplications) => currentApplications.map((item) =>
                item.id === application.id ? application : item
            ));
            throw error;
        }
    }

    return (
        <section className="application-tracker-page">
            <p className="application-tracker-sr-only" role="status" aria-live="polite">
                {operationMessage}
            </p>
            <div className="application-tracker-heading">
                <div>
                    <h1>Keep your next move in sight.</h1>
                    <p>Track every opportunity from saved job to offer.</p>
                </div>
                <div className="application-tracker-heading__actions">
                    <div className="application-view-toggle" role="group" aria-label="Application view">
                        <button
                            type="button"
                            className={view === 'kanban' ? 'application-view-toggle__active' : undefined}
                            aria-pressed={view === 'kanban'}
                            onClick={() => setView('kanban')}
                        >
                            Kanban
                        </button>
                        <button
                            type="button"
                            className={view === 'list' ? 'application-view-toggle__active' : undefined}
                            aria-pressed={view === 'list'}
                            onClick={() => setView('list')}
                        >
                            List
                        </button>
                        <button
                            type="button"
                            className={analyticsOpen ? 'application-view-toggle__active' : undefined}
                            aria-pressed={analyticsOpen}
                            onClick={() => setView('analytics')}
                        >
                            Analytics
                        </button>
                    </div>
                    <span className="application-tracker-demo-badge">
                        Demo · Database data
                    </span>
                    <button
                        type="button"
                        onClick={() => {
                            setOperationMessage(null);
                            setCreatingApplication(true);
                        }}
                    >
                        Add application
                    </button>
                    {!analyticsOpen && <label className="application-archive-filter">
                        <span>Archive view</span>
                        <select
                            aria-label="Filter by archive state"
                            value={archiveFilter}
                            onChange={(event) => {
                                setArchiveFilter(
                                    event.target.value as 'active' | 'archived' | 'all',
                                );
                                setCurrentPage(1);
                            }}
                        >
                            <option value="active">Active</option>
                            <option value="archived">Archived</option>
                            <option value="all">All</option>
                        </select>
                    </label>}
                </div>
            </div>

            {analyticsOpen && (
                <Suspense fallback={<div className="application-tracker-state" role="status">Loading application analytics…</div>}>
                    <ApplicationAnalytics
                        filters={analyticsFilters}
                        onFiltersChange={setAnalyticsFilters}
                        onReturnToTracker={() => setView(preferredView)}
                        revision={analyticsRevision}
                    />
                </Suspense>
            )}

            {!analyticsOpen && loading && (
                <div className="application-tracker-state" role="status">
                    <span className="application-tracker-state__badge">Loading</span>
                    <h2>Retrieving tracked applications…</h2>
                    <p>Loading all fictional application records from SquareOne.</p>
                </div>
            )}

            {!analyticsOpen && error && (
                <div
                    className="application-tracker-state application-tracker-state--error"
                    role="alert"
                >
                    <span className="application-tracker-state__badge">
                        Unable to load
                    </span>
                    <h2>We couldn’t retrieve your application tracker.</h2>
                    <p>
                        {error} Check that the Django API is available, then try
                        again.
                    </p>
                    <button type="button" onClick={retryLoadingApplications}>
                        Retry
                    </button>
                </div>
            )}

            {!analyticsOpen && !loading && !error && applications.length === 0 && (
                <div className="application-tracker-state">
                    <span className="application-tracker-state__badge">No records</span>
                    <h2>No applications are being tracked yet.</h2>
                    <p>
                        Applications you add or save from SquareOne will appear here.
                    </p>
                </div>
            )}

            {!analyticsOpen && !loading && !error && applications.length > 0 && (
                <>
                    <div
                        className="application-overview"
                        aria-label="Application overview"
                    >
                        {OVERVIEW_STATUSES.map(({ value, label }) => (
                            <article className="application-overview__card" key={value}>
                                <strong>{statusCounts[value]}</strong>
                                <span>{label}</span>
                            </article>
                        ))}
                    </div>

                    <div className="application-tracker-toolbar">
                        <div className="application-tracker-toolbar__summary">
                            <h2>{view === 'kanban' ? 'Command center' : 'All opportunities'} ({applications.length})</h2>
                            {hasActiveFilters && (
                                <span>
                                    {(view === 'kanban' ? searchFilteredApplications : filteredApplications).length}{' '}
                                    {(view === 'kanban' ? searchFilteredApplications : filteredApplications).length === 1
                                        ? 'match'
                                        : 'matches'}
                                </span>
                            )}
                        </div>

                        <form
                            className="application-tracker-search"
                            onSubmit={handleSearch}
                        >
                            <label>
                                <span className="application-tracker-sr-only">
                                    Search company or role
                                </span>
                                <input
                                    type="search"
                                    value={searchInput}
                                    onChange={(event) =>
                                        setSearchInput(event.target.value)
                                    }
                                    placeholder="Search company or role…"
                                />
                            </label>
                            <button type="submit">Search</button>
                        </form>

                        {view === 'list' && (
                            <label className="application-tracker-filter">
                                <span className="application-tracker-sr-only">
                                    Filter by application status
                                </span>
                                <select
                                    value={statusFilter}
                                    onChange={(event) => {
                                        setStatusFilter(
                                            event.target.value as 'all' | ApplicationStatus,
                                        );
                                        setCurrentPage(1);
                                    }}
                                >
                                    <option value="all">All statuses</option>
                                    {APPLICATION_STATUSES.map(
                                        ({ value, label }) => (
                                            <option value={value} key={value}>
                                                {label}
                                            </option>
                                        ),
                                    )}
                                </select>
                            </label>
                        )}

                        {hasActiveFilters && (
                            <button
                                className="application-tracker-clear"
                                type="button"
                                onClick={clearFilters}
                            >
                                Clear
                            </button>
                        )}

                    </div>

                    {(view === 'kanban' ? searchFilteredApplications : filteredApplications).length === 0 ? (
                        <div className="application-tracker-state">
                            <span className="application-tracker-state__badge">
                                No matches
                            </span>
                            <h2>No applications match these filters.</h2>
                            <p>Try another company, role, or status.</p>
                            <button type="button" onClick={clearFilters}>
                                Clear filters
                            </button>
                        </div>
                    ) : view === 'kanban' ? (
                        <ApplicationKanbanBoard
                            applications={searchFilteredApplications}
                            onOpenApplication={(application) => {
                                setOperationMessage(null);
                                setViewingApplication(application);
                            }}
                            onStatusChange={handleBoardStatusChange}
                        />
                    ) : (
                        <>
                            <div className="application-table-wrap">
                                <table className="application-table">
                                    <caption className="application-tracker-sr-only">
                                        Tracked application records
                                    </caption>
                                    <thead>
                                        <tr>
                                            <th scope="col">Role / Company</th>
                                            <th scope="col">Status</th>
                                            <th scope="col">Date added</th>
                                            <th scope="col">Applied on</th>
                                            <th scope="col">Notes</th>
                                            <th scope="col">Action</th>
                                        </tr>
                                    </thead>
                                    <tbody>
                                        {visibleApplications.map((application) => (
                                            <tr
                                                className={application.archived_at ? 'application-table__row--archived' : undefined}
                                                key={application.id}
                                            >
                                                <td data-label="Role / Company">
                                                    <strong>
                                                        {application.job_title ||
                                                            'Job title unavailable'}
                                                    </strong>
                                                    <span>
                                                        {application.company ||
                                                            'Company unavailable'}
                                                    </span>
                                                    {application.archived_at && (
                                                        <span className="application-archived-badge">
                                                            Archived
                                                        </span>
                                                    )}
                                                </td>
                                                <td data-label="Status">
                                                    <ApplicationStatusBadge
                                                        status={application.status}
                                                    />
                                                </td>
                                                <td data-label="Date added">
                                                    {formatDate(application.created_at)}
                                                </td>
                                                <td data-label="Applied on">
                                                    {formatDate(application.applied_date)}
                                                </td>
                                                <td data-label="Notes">
                                                    {application.notes || 'No notes added.'}
                                                </td>
                                                <td data-label="Action">
                                                    <div className="application-table__actions">
                                                        {application.job ? (
                                                            <Link to={`/jobs/${application.job}`}>
                                                                View job
                                                            </Link>
                                                        ) : application.source === 'manual' ? (
                                                            <span className="application-table__unavailable">
                                                                Manual entry
                                                            </span>
                                                        ) : (
                                                            <span className="application-table__unavailable">
                                                                Job unavailable
                                                            </span>
                                                        )}
                                                        <button
                                                            type="button"
                                                            onClick={() => {
                                                                setOperationMessage(null);
                                                                setViewingApplication(application);
                                                            }}
                                                        >
                                                            View details
                                                        </button>
                                                    </div>
                                                </td>
                                            </tr>
                                        ))}
                                    </tbody>
                                </table>
                            </div>

                            <nav
                                className="application-pagination"
                                aria-label="Application table pagination"
                            >
                                <span>
                                    Showing{' '}
                                    {(activePage - 1) * APPLICATIONS_PER_PAGE + 1}–
                                    {Math.min(
                                        activePage * APPLICATIONS_PER_PAGE,
                                        filteredApplications.length,
                                    )}{' '}
                                    of {filteredApplications.length}
                                </span>
                                <div className="application-pagination__controls">
                                    <button
                                        type="button"
                                        disabled={activePage === 1}
                                        onClick={() =>
                                            setCurrentPage(activePage - 1)
                                        }
                                    >
                                        ‹ Previous
                                    </button>
                                    {visiblePageNumbers.map((pageNumber) => (
                                        <button
                                            className={
                                                pageNumber === activePage
                                                    ? 'application-pagination__page application-pagination__page--active'
                                                    : 'application-pagination__page'
                                            }
                                            type="button"
                                            aria-current={
                                                pageNumber === activePage
                                                    ? 'page'
                                                    : undefined
                                            }
                                            onClick={() => setCurrentPage(pageNumber)}
                                            key={pageNumber}
                                        >
                                            {pageNumber}
                                        </button>
                                    ))}
                                    <button
                                        type="button"
                                        disabled={activePage === totalPages}
                                        onClick={() =>
                                            setCurrentPage(activePage + 1)
                                        }
                                    >
                                        Next ›
                                    </button>
                                </div>
                            </nav>
                        </>
                    )}

                </>
            )}

            {editingApplication && (
                <ApplicationEditDialog
                    application={editingApplication}
                    onClose={() => {
                        setEditingApplication(null);
                        resumeDetailsAfterCancel();
                    }}
                    onMissing={handleApplicationMissing}
                    onUpdated={handleApplicationUpdated}
                />
            )}
            {creatingApplication && (
                <ApplicationCreateDialog
                    onClose={() => setCreatingApplication(false)}
                    onCreated={handleApplicationCreated}
                />
            )}
            {viewingApplication && (
                <ApplicationDetailsDialog
                    application={viewingApplication}
                    onClose={() => setViewingApplication(null)}
                    onEdit={(application) => openManagementFromDetails(application, 'edit')}
                    onArchiveChange={(application) => openManagementFromDetails(application, 'archive')}
                    onDelete={(application) => openManagementFromDetails(application, 'delete')}
                />
            )}
            {changingArchiveApplication && (
                <ApplicationArchiveDialog
                    application={changingArchiveApplication}
                    onClose={() => {
                        setChangingArchiveApplication(null);
                        resumeDetailsAfterCancel();
                    }}
                    onUpdated={handleArchiveUpdated}
                />
            )}
            {deletingApplication && (
                <ApplicationDeleteDialog
                    application={deletingApplication}
                    onClose={() => {
                        setDeletingApplication(null);
                        resumeDetailsAfterCancel();
                    }}
                    onDeleted={handleApplicationDeleted}
                />
            )}
        </section>
    );
}

export default ApplicationTracker;
