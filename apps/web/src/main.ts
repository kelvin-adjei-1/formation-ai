import { Component, OnInit, signal } from '@angular/core';
import { bootstrapApplication } from '@angular/platform-browser';
import { FormsModule } from '@angular/forms';
import { DatePipe } from '@angular/common';
import { HttpClient, HttpErrorResponse, provideHttpClient } from '@angular/common/http';

interface Project { id: string; name: string; repository: string; baseCommit: string }
interface Task { taskId: string; runId: string; description: string; status: string; createdAt: string }
interface PlanContent {
  source: string; userStory: string; acceptanceCriteria: string[]; assumptions: string[];
  proposedFiles: string[]; proposedTests: string[]; risks: string[]; executionBudget: string;
}
interface Plan {
  runId: string; version: number; artifactHash: string; status: string;
  baseCommit: string; content: PlanContent;
}

@Component({
  selector: 'app-root', standalone: true, imports: [FormsModule, DatePipe],
  template: `
  <header><a href="/" class="brand">F<span>FormationAI</span></a><span class="phase">PLANNING DEMO</span></header>
  <main>
    <section class="intro"><p class="eyebrow">YOUR ENGINEERING WORKSPACE</p>
      <h1>Start with a clear task.</h1>
      <p>Capture a request, review an illustrative plan, and record a decision.</p>
    </section>
    <div class="layout">
      <section class="card">
        <h2>New development task</h2><p class="muted">Describe the outcome and how you'll know it works.</p>
        <form (ngSubmit)="submit()">
          <label for="project">Repository</label>
          <select id="project" name="project" [(ngModel)]="projectId" required [disabled]="loading()">
            @for (p of projects(); track p.id) { <option [value]="p.id">{{p.name}} · {{p.repository}}</option> }
          </select>
          <label for="description">What should change?</label>
          <textarea id="description" name="description" [(ngModel)]="description" minlength="10" maxlength="4000" rows="7" required
            placeholder="Add a health endpoint returning a documented status response, with a passing test."></textarea>
          <div class="form-footer"><small>{{description.length}} / 4000 characters</small>
            <button type="submit" [disabled]="saving() || loading() || !projectId || description.trim().length < 10">
              {{saving() ? 'Creating…' : 'Create mock plan →'}}
            </button>
          </div>
        </form>
        <p class="notice"><strong>Local demo only.</strong> Plans are templates, not AI analysis. Approvals do not start work.
          No authentication, repository edits, test execution, or publication is enabled.</p>
        @if (message()) { <p role="status" class="success">{{message()}}</p> }
        @if (error()) { <p role="alert" class="error">{{error()}}</p> }
      </section>
      <aside><div class="card compact"><p class="eyebrow">THE WORKFLOW</p>
        <ol><li class="active">Submit a requirement <span>Available now</span></li>
          <li class="active">Review a mock plan <span>Available now</span></li>
          <li>Implement, test & review <span>Not yet enabled</span></li>
          <li>Approve a pull request <span>Not yet enabled</span></li></ol>
      </div><p class="aside-note">One fixture repository.<br>Review before execution.</p></aside>
    </div>
    <section class="history"><div class="section-title"><h2>Saved tasks</h2>
      <button class="link" type="button" (click)="load()">Refresh</button></div>
      @if (loading()) { <p class="muted" role="status">Connecting to your workspace…</p> }
      @else if (tasks().length === 0 && !error()) { <div class="empty">Your first task starts here. Create a mock plan above.</div> }
      @for (t of tasks(); track t.taskId) {
        <article class="task"><div><h3>{{t.description}}</h3>
          <p>{{t.createdAt | date:'medium'}} · Run {{t.runId}}</p>
          <button class="link" type="button" (click)="showPlan(t.runId)">Review plan →</button></div>
          <span class="badge">{{statusLabel(t.status)}}</span></article>
      }
    </section>
    @if (selectedRun()) {
      <section class="history card plan" aria-labelledby="plan-heading">
        <div class="section-title"><div><p class="eyebrow">PLAN REVIEW · MOCK</p><h2 id="plan-heading">Review the proposed approach</h2></div>
          <button class="link" type="button" (click)="closePlan()">Close</button></div>
        @if (planLoading()) { <p role="status" class="muted">Loading plan…</p> }
        @if (planError()) { <p role="alert" class="error">{{planError()}}</p> }
        @if (plan(); as p) {
          <p class="notice">This deterministic template does not inspect the repository or use OpenAI.
            Review and refine its criteria before relying on them. A decision will not run code.</p>
          <div class="plan-meta"><span>Version {{p.version}}</span><span>{{statusLabel(p.status)}}</span></div>
          <h3>Request</h3><p class="plan-text">{{p.content.userStory}}</p>
          <h3>Suggested acceptance criteria</h3><ul>@for (item of p.content.acceptanceCriteria; track $index) { <li>{{item}}</li> }</ul>
          <h3>Assumptions</h3><ul>@for (item of p.content.assumptions; track $index) { <li>{{item}}</li> }</ul>
          <h3>Proposed files</h3><ul>@for (item of p.content.proposedFiles; track $index) { <li>{{item}}</li> }</ul>
          <h3>Proposed tests</h3><ul>@for (item of p.content.proposedTests; track $index) { <li>{{item}}</li> }</ul>
          <h3>Risks and budget</h3><ul>@for (item of p.content.risks; track $index) { <li>{{item}}</li> }</ul>
          <p class="plan-text">{{p.content.executionBudget}}</p>
          <p class="detail">Pinned commit <code>{{p.baseCommit}}</code><br>Plan SHA-256 <code>{{p.artifactHash}}</code></p>
          @if (p.status === 'AwaitingPlanApproval') {
            <div class="actions"><button type="button" [disabled]="deciding()" (click)="decide(true)">Approve plan</button>
              <button type="button" class="secondary" [disabled]="deciding()" (click)="decide(false)">Reject plan</button></div>
          } @else { <p class="notice">Decision recorded. Execution is not available in this milestone.</p> }
        }
      </section>
    }
  </main><footer>FORMATIONAI <span>Local planning demo · v0.2</span></footer>`
})
class App implements OnInit {
  projects = signal<Project[]>([]); tasks = signal<Task[]>([]); loading = signal(true);
  saving = signal(false); deciding = signal(false); error = signal(''); message = signal('');
  selectedRun = signal(''); plan = signal<Plan | null>(null); planLoading = signal(false); planError = signal('');
  projectId = ''; description = '';
  constructor(private http: HttpClient) {}
  ngOnInit() { this.load(); }
  load() {
    this.loading.set(true); this.error.set('');
    this.http.get<Project[]>('/api/projects').subscribe({
      next: p => {
        this.projects.set(p);
        if (!p.some(project => project.id === this.projectId)) this.projectId = p[0]?.id ?? '';
        this.http.get<Task[]>('/api/tasks').subscribe({
          next: t => { this.tasks.set(t); this.loading.set(false); },
          error: () => this.connectionError()
        });
      }, error: () => this.connectionError()
    });
  }
  connectionError() { this.loading.set(false); this.error.set('Could not connect to the workspace. Check that the API and database are running.'); }
  submit() {
    if (this.saving() || !this.projectId || this.description.trim().length < 10 || this.description.trim().length > 4000) return;
    this.saving.set(true); this.error.set(''); this.message.set('');
    this.http.post<{runId: string}>('/api/tasks', {projectId: this.projectId, description: this.description.trim()}).subscribe({
      next: r => { this.saving.set(false); this.description = ''; this.message.set('Task saved and mock plan created.'); this.load(); this.showPlan(r.runId); },
      error: (e: HttpErrorResponse) => { this.saving.set(false); this.error.set(e.status === 400 ? 'Check the task details and try again.' : 'Could not save the task. Please try again.'); }
    });
  }
  showPlan(runId: string) {
    this.selectedRun.set(runId); this.plan.set(null); this.planError.set(''); this.planLoading.set(true);
    this.http.get<Plan>('/api/runs/' + runId + '/plan').subscribe({
      next: p => { if (this.selectedRun() === runId) { this.plan.set(p); this.planLoading.set(false); } },
      error: (e: HttpErrorResponse) => {
        if (this.selectedRun() === runId) {
          this.planLoading.set(false);
          this.planError.set(e.status === 404 ? 'This older task has no mock plan. Create a new task to review one.' : 'Could not load the plan. Try again.');
        }
      }
    });
  }
  closePlan() { this.selectedRun.set(''); this.plan.set(null); this.planError.set(''); }
  decide(approved: boolean) {
    const p = this.plan();
    if (!p || this.deciding() || p.status !== 'AwaitingPlanApproval') return;
    this.deciding.set(true); this.planError.set('');
    this.http.post('/api/runs/' + p.runId + '/plan-approval', {
      planVersion: p.version, artifactHash: p.artifactHash, approved
    }).subscribe({
      next: () => { this.deciding.set(false); this.load(); if (this.selectedRun() === p.runId) this.showPlan(p.runId); },
      error: (e: HttpErrorResponse) => {
        this.deciding.set(false);
        if (this.selectedRun() === p.runId) this.planError.set(e.status === 409
          ? 'The plan or its status changed. Reopen the plan before deciding.' : 'Could not record the decision. Try again.');
      }
    });
  }
  statusLabel(status: string) {
    return ({AwaitingPlanApproval: 'Awaiting review', PlanApproved: 'Approved', PlanRejected: 'Rejected'} as Record<string, string>)[status] ?? status;
  }
}
bootstrapApplication(App, {providers: [provideHttpClient()]}).catch(console.error);
