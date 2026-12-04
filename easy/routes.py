import csv
import json
import io
import re
from datetime import datetime, timedelta, date, timezone
from decimal import Decimal, ROUND_HALF_UP
from functools import wraps
from urllib.parse import urlsplit
from flask import Blueprint, render_template, request, redirect, url_for, flash, abort, session, send_file, current_app, jsonify
from flask_login import current_user, login_user, logout_user, login_required
from sqlalchemy import or_, func, case
from sqlalchemy.orm import selectinload
from werkzeug.security import generate_password_hash, check_password_hash
from . import db, limiter, today
from .models import User, Client, Vehicle, Order, Item, Check, Event, Photo, STATUSES, STATUS_MOVEMENTS, WORKSHOP_ZONE, ENTRY_CHECKS, EXIT_CHECKS, utcnow
from .forms import LoginForm, ClientForm, OrderForm, ItemForm, StatusForm, PhotoForm, PhotoEditForm, UserForm, FlowForm, ServiceForm, FlowStepForm, FinalizedForm, CoverForm

from .media import configure_photos, image_public_id, prepare_image, save_image, serve_image

web=Blueprint('web',__name__)
DUMMY_HASH=generate_password_hash('dummy-password-never-a-login')

TEAM_ENDPOINTS = frozenset({
    'web.login', 'web.logout', 'web.dashboard', 'web.service_worker',
    'web.workshop_tv', 'web.workshop_tv_data', 'web.workshop_tv_order',
    'web.order_cover', 'web.client_logo', 'web.photo_view',
})


@web.before_request
def restrict_team_to_workshop():
    if request.endpoint not in TEAM_ENDPOINTS and current_user.is_authenticated and current_user.role == 'equipe':
        abort(403)


def admin_required(fn):
    @wraps(fn)
    @login_required
    def wrapped(*args,**kwargs):
        if current_user.role!='admin':abort(403)
        return fn(*args,**kwargs)
    return wrapped

def get_order(ident,**kwargs):
    order=db.get_or_404(Order,ident,**kwargs)
    if order.deleted_at:abort(404)
    return order

def event(order,message,invalidate_ready=False):
    stamp=utcnow()
    db.session.add(Event(order=order,user_id=current_user.id,created_at=stamp,description=message))
    order.updated_at=stamp

def mutable(order):
    submitted=request.form.get('version')
    if submitted is None or submitted!=str(order.version):
        abort(409,description='A OS foi alterada. Atualize a página e tente novamente.')

def keep_discount_valid(order,subtotal):
    if order.discount>subtotal:
        previous=order.discount;order.discount=max(subtotal,Decimal('0'))
        event(order,f'Desconto histórico ajustado de {previous} para {order.discount} após alteração dos itens.')

def order_choices(form,order=None):
    condition=Client.active.is_(True) & Client.deleted_at.is_(None)
    if order:condition=or_(condition,Client.id==order.client_id)
    clients=db.session.scalars(db.select(Client).where(condition).order_by(Client.name)).all()
    form.client_id.choices=[(client.id,client.name) for client in clients]

def populate_order(form,order):
    for name in ['client_id','entry_date','due_date','mileage','responsible','problem','diagnosis','notes']:
        value=getattr(form,name).data
        if name in ['responsible','problem','diagnosis','notes']:value=(value or '').strip()
        setattr(order,name,value)
    order.vehicle_plate=re.sub(r'[\s-]','',(form.plate.data or '').strip().upper())
    order.vehicle_model=(form.model.data or '').strip()
    order.vehicle_fleet=(form.fleet.data or '').strip()
    # A relação antiga fica interna para compatibilidade; nunca altera outra OS.
    if order.vehicle_plate:
        vehicle=db.session.scalar(db.select(Vehicle).where(Vehicle.plate==order.vehicle_plate))
        if vehicle is None:
            vehicle=Vehicle(plate=order.vehicle_plate,model=order.vehicle_model,
                            fleet=order.vehicle_fleet,client_id=form.client_id.data)
            db.session.add(vehicle)
        order.vehicle=vehicle
    else:
        order.vehicle=None


def validate_order(form,order=None):
    if form.due_date.data and form.entry_date.data and form.due_date.data<form.entry_date.data:
        form.due_date.errors.append('A entrega prevista deve ser igual ou posterior à entrada.');return False
    client=db.session.get(Client,form.client_id.data)
    if not client or (not client.active and (not order or order.client_id!=client.id)):
        form.client_id.errors.append('Selecione um cliente ativo.');return False
    plate=re.sub(r'[\s-]','',(form.plate.data or '').strip().upper())
    if len(plate)>10:
        form.plate.errors.append('Informe uma identificação de até 10 caracteres.');return False
    number=(form.number.data or '').strip().upper()
    existing=db.session.scalar(db.select(Order).where(Order.number==number)) if number else None
    if existing and (not order or existing.id!=order.id):
        form.number.errors.append('Este número de OS já está em uso.');return False
    return True

@web.route('/login',methods=['GET','POST'])
@limiter.limit('10 per minute')
def login():
    if current_user.is_authenticated:
        return redirect(url_for('web.workshop_tv' if current_user.role == 'equipe' else 'web.dashboard'))
    form=LoginForm()
    if form.validate_on_submit():
        username=form.username.data.strip().lower()
        user=db.session.scalar(db.select(User).where(User.username==username).with_for_update())
        valid=user.check_password(form.password.data) if user else check_password_hash(DUMMY_HASH,form.password.data)
        if user and user.active and valid and (not user.locked_until or user.locked_until<=utcnow()):
            user.failures=0;user.locked_until=None;db.session.commit()
            session.clear();login_user(user,remember=False);session.permanent=True
            if user.role == 'equipe':
                return redirect(url_for('web.workshop_tv'))
            target=request.args.get('next','')
            parsed=urlsplit(target)
            return redirect(target if target.startswith('/') and not target.startswith('//') and not parsed.netloc and not parsed.scheme and '\\' not in target else url_for('web.dashboard'))
        if user and (not user.locked_until or user.locked_until<=utcnow()):
            user.failures+=1
            if user.failures>=5:user.locked_until=utcnow()+timedelta(minutes=15);user.failures=0
            db.session.commit()
        else:db.session.rollback()
        flash('Usuário ou senha inválidos, ou acesso temporariamente bloqueado.','error')
    return render_template('login.html',form=form)

@web.post('/logout')
@login_required
def logout():
    logout_user();session.clear();return redirect(url_for('web.login'))

def active_workshop():
    # Financial milestones never imply delivery. Explicit delivery/finalization does.
    return (Order.deleted_at.is_(None) & Order.finalized.is_(False)
            & Order.delivered_date.is_(None) & Order.delivered_at.is_(None)
            & ~Order.status.in_(['Entregue', 'Cancelada']))


@web.get('/')
@login_required
def dashboard():
    if current_user.role == 'equipe':
        return redirect(url_for('web.workshop_tv'))
    active = active_workshop()
    day = today()
    ready = Order.workshop_status == 'Pronto para entrega'
    view = request.args.get('view', '')
    conditions = {'late': Order.due_date < day, 'today': Order.due_date == day, 'ready': ready}
    condition = active & conditions[view] if view in conditions else active
    q = request.args.get('q', '').strip()[:150]
    if q:
        condition = condition & or_(Order.number.ilike('%' + q + '%'),
            func.coalesce(Order.vehicle_plate, Vehicle.plate).ilike('%' + q + '%'),
            Client.name.ilike('%' + q + '%'))
    totals = db.session.execute(db.select(
        func.count(case((active, 1))),
        func.count(case((active & (Order.due_date == day), 1))),
        func.count(case((active & (Order.due_date < day), 1))),
        func.count(case((active & ready, 1))),
        func.count(case((condition, 1)))).select_from(Order).join(Client, Order.client_id == Client.id).outerjoin(Vehicle, Order.vehicle_id == Vehicle.id)).one()
    counts = dict(zip(['open', 'today', 'late', 'ready'], totals[:4]))
    # Join the vehicle of this OS, never every vehicle of the customer. The
    # latter duplicates rows, inflates KPIs and consumes the pagination limit.
    query = db.select(Order).join(Client, Order.client_id == Client.id).outerjoin(Vehicle, Order.vehicle_id == Vehicle.id).where(condition).options(
        db.joinedload(Order.vehicle), db.joinedload(Order.client), selectinload(Order.items))
    priority = case((Order.due_date < day, 1), (ready, 2),
                    (Order.workshop_status == 'Em serviço', 0), else_=3)
    page = db.paginate(query.order_by(priority, Order.due_date.asc().nulls_last(), Order.id),
                       per_page=24, error_out=False, count=False)
    page.total = totals[4]
    return render_template('dashboard.html', orders=page.items, page=page, counts=counts, view=view, q=q)

@web.get('/modo-tv')
@login_required
def workshop_tv():
    return render_template('workshop_tv.html')


def tv_deadline(order):
    if current_user.role == 'admin':
        return order.due_date
    return order.workshop_due_date or order.due_date


@web.get('/modo-tv/dados')
@login_required
def workshop_tv_data():
    day=today()
    active=active_workshop()
    orders=db.session.scalars(db.select(Order).where(active)
        .options(db.joinedload(Order.vehicle),db.joinedload(Order.client),selectinload(Order.items),
            selectinload(Order.checks),selectinload(Order.photos),selectinload(Order.events).joinedload(Event.user))
        .order_by(Order.due_date.asc().nulls_last(),Order.id)).all()
    deadlines={order.id: tv_deadline(order) for order in orders}
    overdue_ids = {order_id for order_id, due in deadlines.items() if due and due < day}
    orders.sort(key=lambda order: (deadlines[order.id] is None, deadlines[order.id], order.id))
    return jsonify(
        open=len(orders),
        late=len(overdue_ids),
        html=render_template('workshop_tv_cards.html',orders=orders,day=day,deadlines=deadlines,overdue_ids=overdue_ids),
    )


@web.get('/modo-tv/os/<int:ident>')
@login_required
def workshop_tv_order(ident):
    order=get_order(ident,options=[db.joinedload(Order.vehicle),db.joinedload(Order.client),
        selectinload(Order.items),selectinload(Order.checks),selectinload(Order.photos),
        selectinload(Order.events).joinedload(Event.user)])
    return render_template('workshop_tv_order.html',order=order,due=tv_deadline(order))



@web.get('/clientes')
@login_required
def clients():
    q=request.args.get('q','').strip()[:150]
    query=db.select(Client).where(Client.deleted_at.is_(None))
    if q:query=query.where(Client.name.ilike('%'+q+'%'))
    page=db.paginate(query.order_by(Client.name),per_page=30,error_out=False)
    return render_template('clients.html',page=page,q=q)

@web.route('/clientes/novo',methods=['GET','POST'])
@web.route('/clientes/<int:ident>/editar',methods=['GET','POST'])
@login_required
def client_form(ident=None):
    obj=db.get_or_404(Client,ident) if ident else Client()
    if ident and obj.deleted_at:abort(404)
    form=ClientForm(obj=obj if ident else None)
    if form.validate_on_submit() and prepare_image('logo',form.logo_file):
        for key in ('name','document','phone','email','address','notes','active'):
            setattr(obj,key,form[key].data)
        save_image(obj,'logo',form.logo_file,form.remove_logo.data)
        obj.name=obj.name.strip();db.session.add(obj);db.session.commit()
        flash('Cliente salvo.','success');return redirect(url_for('web.clients'))
    return render_template('form.html',form=form,title='Editar cliente' if ident else 'Novo cliente',back=url_for('web.clients'),
        image_url=url_for('web.client_logo',ident=obj.id,v=obj.logo_key) if obj.logo_key else None)

@web.post('/clientes/<int:ident>/excluir')
@admin_required
def client_delete(ident):
    client=db.get_or_404(Client,ident)
    if client.deleted_at:abort(404)
    client.deleted_at=utcnow()
    client.active=False
    db.session.commit()
    flash('Cliente excluído. As OS existentes foram preservadas.','success')
    return redirect(url_for('web.clients'))

# Links antigos continuam válidos, mas não há cadastro separado de veículos.
@web.get('/veiculos')
@login_required
def vehicles():
    return redirect(url_for('web.orders'))

@web.route('/veiculos/novo',methods=['GET','POST'])
@web.route('/veiculos/<int:ident>/editar',methods=['GET','POST'])
@login_required
def vehicle_form(ident=None):
    return redirect(url_for('web.order_new'),code=303 if request.method=='POST' else 302)

@web.get('/veiculos/<int:ident>')
@login_required
def vehicle_history(ident):
    vehicle=db.get_or_404(Vehicle,ident)
    return redirect(url_for('web.orders',q=vehicle.plate))

def filtered_orders():
    query=db.select(Order).where(Order.deleted_at.is_(None)).outerjoin(Vehicle).join(Client,Order.client_id==Client.id).options(db.joinedload(Order.vehicle),db.joinedload(Order.client),selectinload(Order.items))
    q=request.args.get('q','').strip()[:150];status=request.args.get('status','')
    if q:query=query.where(or_(Order.number.ilike('%'+q+'%'),func.coalesce(Order.vehicle_plate,Vehicle.plate).ilike('%'+q+'%'),func.coalesce(Order.vehicle_fleet,Vehicle.fleet).ilike('%'+q+'%'),Client.name.ilike('%'+q+'%')))
    if status in ('Faturado', 'Recebido'):
        field = Order.invoiced_date if status == 'Faturado' else Order.received_date
        query = query.where(or_(field.is_not(None), Order.status == status))
    elif status in STATUSES:
        query = query.where(Order.workshop_status == status)
    if request.args.get('open')=='1':query=query.where(active_workshop())
    if request.args.get('finance')=='1':query=query.where(or_(Order.delivered_date.is_not(None),Order.invoiced_date.is_not(None)),Order.received_date.is_(None))
    if request.args.get('due')=='today':query=query.where(Order.due_date==today(),active_workshop())
    if request.args.get('due')=='late':query=query.where(Order.due_date<today(),active_workshop())
    state = request.args.get('state', '')
    if state == 'active': query = query.where(active_workshop())
    elif state == 'ready': query = query.where(active_workshop(), Order.workshop_status == 'Pronto para entrega')
    elif state == 'delivered': query = query.where(or_(Order.delivered_date.is_not(None), Order.delivered_at.is_not(None), Order.status == 'Entregue'))
    elif state == 'finalized': query = query.where(Order.finalized.is_(True))
    finance = request.args.get('financial', '')
    if finance == 'unbilled': query = query.where(Order.invoiced_date.is_(None), Order.invoiced_at.is_(None), ~Order.status.in_(['Faturado','Recebido']))
    elif finance == 'receivable': query = query.where(or_(Order.invoiced_date.is_not(None), Order.invoiced_at.is_not(None), Order.status == 'Faturado'), Order.received_date.is_(None), Order.received_at.is_(None), Order.status != 'Recebido')
    elif finance == 'received': query = query.where(or_(Order.received_date.is_not(None), Order.received_at.is_not(None), Order.status == 'Recebido'))
    for key,operator in [('start',lambda d:Order.entry_date>=d),('end',lambda d:Order.entry_date<=d)]:
        raw=request.args.get(key)
        if raw:
            try:query=query.where(operator(date.fromisoformat(raw)))
            except ValueError:abort(400,description='Data de filtro inválida.')
    return query.order_by(Order.entry_date.desc(),Order.id.desc())

@web.get('/ordens')
@login_required
def orders():
    page=db.paginate(filtered_orders(),per_page=25,error_out=False)
    return render_template('orders.html',page=page,title='Ordens de serviço',q=request.args.get('q',''),status=request.args.get('status',''),vehicle=None)

def linked_order(order, include_deleted=False):
    condition = Order.id == order.parent_order_id if order.parent_order_id else Order.parent_order_id == order.id
    if not include_deleted:
        condition = condition & Order.deleted_at.is_(None)
    return db.session.scalar(db.select(Order).where(condition))


def require_unlinked(order):
    if linked_order(order, include_deleted=True):
        abort(409, description='Esta OS já possui um vínculo. Desvincule antes de vincular outra.')


@web.post('/ordens/<int:ident>/vincular')
@login_required
def order_link(ident):
    order = get_order(ident)
    mutable(order)
    number = request.form.get('linked_number', '').strip().upper()
    other = db.session.scalar(db.select(Order).where(Order.number == number,
        Order.client_id == order.client_id, Order.deleted_at.is_(None))) if number else None
    if other is None or other.id == order.id:
        flash('Informe o número de outra OS do mesmo cliente.','error')
    else:
        require_unlinked(order)
        require_unlinked(other)
        other.parent_order_id = order.id
        event(order,f'OS {other.number} vinculada ao atendimento.')
        event(other,f'OS {order.number} vinculada ao atendimento.')
        db.session.commit()
        flash('Ordens vinculadas.','success')
    return redirect(url_for('web.order_detail',ident=ident))


@web.post('/ordens/<int:ident>/desvincular')
@login_required
def order_unlink(ident):
    order = get_order(ident)
    mutable(order)
    other = linked_order(order)
    if not other:abort(404)
    child = order if order.parent_order_id else other
    child.parent_order_id = None
    event(order,f'Vínculo com a OS {other.number} removido.')
    event(other,f'Vínculo com a OS {order.number} removido.')
    db.session.commit()
    flash('Vínculo removido. As duas OS continuam cadastradas.','success')
    return redirect(url_for('web.order_detail',ident=ident))


@web.route('/ordens/nova',methods=['GET','POST'])
@login_required
def order_new():
    source_id=request.args.get('vinculada_a',type=int)
    source=get_order(source_id) if source_id is not None else None
    if source:require_unlinked(source)
    form=OrderForm()
    order_choices(form,source)
    if source:
        form.client_id.choices=[choice for choice in form.client_id.choices if choice[0]==source.client_id]
        if request.method=='GET':
            form.client_id.data=source.client_id
            form.plate.data=source.plate
            form.model.data=source.model
            form.fleet.data=source.fleet
    if form.validate_on_submit() and validate_order(form) and prepare_image('cover',form.cover_file):
        order=Order(parent_order_id=source.id if source else None);populate_order(form,order);order.entered_at=utcnow();order.status_changed_at=order.entered_at
        if not order.entry_date:order.entry_date=today()
        order.workshop_due_date=form.workshop_due_date.data
        order.number=(form.number.data or '').strip().upper() or None
        save_image(order,'cover',form.cover_file)
        db.session.add(order);db.session.flush()
        if not order.number:order.number=f'OS-{order.created_at.year}-{order.id:06d}'
        for stage,labels in [('entrada',ENTRY_CHECKS),('saida',EXIT_CHECKS)]:
            for label in labels:db.session.add(Check(order=order,stage=stage,label=label))
        event(order,'OS criada.')
        if source:
            event(order,f'Criada no atendimento da OS {source.number}.')
            event(source,f'OS {order.number} criada e vinculada ao atendimento.')
        db.session.commit()
        flash('OS criada. Agora adicione os serviços e as peças.','success')
        return redirect(url_for('web.order_detail',ident=order.id))
    return render_template('order_form.html',form=form,title='Nova ordem de serviço',back=url_for('web.order_detail',ident=source.id) if source else url_for('web.orders'),source=source,empty=not form.client_id.choices,empty_message='Cadastre um cliente ativo para abrir uma OS. O veículo é preenchido aqui.')

@web.route('/ordens/<int:ident>/editar',methods=['GET','POST'])
@login_required
def order_edit(ident):
    order=get_order(ident)
    form=OrderForm(obj=order);order_choices(form,order)
    if linked_order(order):
        form.client_id.choices=[choice for choice in form.client_id.choices if choice[0]==order.client_id]
    if request.method=='GET':return redirect(url_for('web.order_detail', ident=ident))
    if form.validate_on_submit():
        mutable(order)
        if validate_order(form,order) and prepare_image('cover',form.cover_file):
            number=(form.number.data or order.number).strip().upper();populate_order(form,order);order.number=number
            if form.workshop_due_date.raw_data:
                order.workshop_due_date = form.workshop_due_date.data
            save_image(order,'cover',form.cover_file,form.remove_cover.data)
            event(order,'Dados da OS atualizados.');db.session.commit();flash('OS atualizada.','success')
            return redirect(url_for('web.order_detail',ident=ident))
    return render_order(order, data_form=form)

@web.get('/ordens/<int:ident>/foto-principal')
@login_required
def order_cover(ident):
    order=get_order(ident)
    return serve_image(order,'cover')

@web.get('/clientes/<int:ident>/logo')
@login_required
def client_logo(ident):
    client=db.get_or_404(Client,ident)
    return serve_image(client,'logo')

@web.post('/ordens/<int:ident>/excluir')
@admin_required
def order_delete(ident):
    order=get_order(ident)
    if request.form.get('version')!=str(order.version):
        abort(409,description='A OS foi alterada. Atualize a página antes de excluir.')
    other=linked_order(order)
    if other:
        child=order if order.parent_order_id else other
        child.parent_order_id=None
        event(other,f'Vínculo encerrado: OS {order.number} excluída.')
    order.deleted_at=utcnow()
    event(order,'OS excluída pelo administrador.',invalidate_ready=False)
    db.session.commit()
    flash('OS excluída.','success')
    return redirect(url_for('web.orders'))

FLOW_CORRECTIONS = {
    'clear_approval': ('Aprovado', 'approved', 'aprovação'),
    'clear_start': ('Em serviço', 'started', 'início do serviço'),
    'clear_ready': ('Pronto para entrega', 'ready', 'pronto para entrega'),
    'clear_delivery': ('Entregue', 'delivered', 'entrega'),
    'clear_invoice': ('Faturado', 'invoiced', 'faturamento'),
    'clear_received': ('Recebido', 'received', 'recebimento'),
}


ROLLBACK_FLOW = ('rollback_flow', 'Voltar o fluxo e limpar as etapas seguintes')


def clear_later_movements(order, target):
    target_index = STATUSES.index(target)
    removed = []
    for status, field, label in FLOW_CORRECTIONS.values():
        if STATUSES.index(status) <= target_index:
            continue
        if getattr(order, field + '_date') or getattr(order, field + '_at'):
            setattr(order, field + '_date', None)
            setattr(order, field + '_at', None)
            removed.append(label)

    return removed


def workshop_timestamp(day, chosen_time=None, previous=None):
    """Resolve a workshop-local date/time to the existing naive UTC convention."""
    local = (previous or utcnow()).replace(tzinfo=timezone.utc).astimezone(WORKSHOP_ZONE)
    effective = datetime.combine(day, chosen_time or local.time(), tzinfo=WORKSHOP_ZONE)
    stamp = effective.astimezone(timezone.utc).replace(tzinfo=None)
    # Historical DST dates can contain nonexistent local times.
    restored = stamp.replace(tzinfo=timezone.utc).astimezone(WORKSHOP_ZONE)
    if restored.replace(tzinfo=None) != effective.replace(tzinfo=None):
        abort(400, description='Esse horário não existe nessa data no horário de Brasília.')
    return stamp


def save_exact_status(order, target, day, chosen_time=None):
    previous = order.status
    movement = STATUS_MOVEMENTS.get(target)
    previous_stamp = getattr(order, movement + '_at') if movement else order.status_changed_at
    stamp = workshop_timestamp(day, chosen_time, previous_stamp)
    # Cancellation is independent of the operational timeline.
    removed = []  # Updating one status must preserve independent milestones.
    if target not in ('Faturado', 'Recebido'):
        order.status = target
    if movement:
        setattr(order, movement + '_date', day)
        setattr(order, movement + '_at', stamp)
        order.status_changed_at = stamp
    else:
        order.status_changed_at = stamp
    message = (f'Financeiro: {target}. Data: {day:%d/%m/%Y}.' if target in ('Faturado', 'Recebido')
               else f'Fluxo atualizado: {previous} → {target}. Data do status: {day:%d/%m/%Y}.')
    local_stamp = stamp.replace(tzinfo=timezone.utc).astimezone(WORKSHOP_ZONE)
    message += f' Horário: {local_stamp:%H:%M:%S} (Brasília).'
    if previous_stamp:
        old_local = previous_stamp.replace(tzinfo=timezone.utc).astimezone(WORKSHOP_ZONE)
        message += f' Registro anterior: {old_local:%d/%m/%Y %H:%M:%S}.'
    if removed:
        message += ' Etapas limpas: ' + ', '.join(removed) + '.'
    event(order, message)


def rollback_order_flow(order, target, reference):
    if not target or target == 'Cancelada':
        flash('Selecione o status para o qual deseja voltar.', 'error')
        return False

    removed = []

    if target != order.status:
        previous = order.status
        order.status = target
        order.status_changed_at = utcnow()
        message = f'Fluxo corrigido: {previous} → {target}.'
    else:
        message = f'Fluxo corrigido a partir de {target}.'
    if removed:
        message += ' Etapas limpas: ' + ', '.join(removed) + '.'
    event(order, message + (f' Observação: {reference}' if reference else ''))
    return True


def configure_flow_correction(form):
    form.action.choices.append(ROLLBACK_FLOW)
    form.action.choices += [(action, label.capitalize()) for action, (_, _, label) in FLOW_CORRECTIONS.items()]
    form.corrected_status.choices = [('', 'Manter status atual')] + [(status, status) for status in STATUSES]


def render_order(order, data_form=None, cover_form=None, edit_forms=None, service_form=None):
    related = linked_order(order)
    data_form = data_form or OrderForm(formdata=None, obj=order, version=str(order.version))
    order_choices(data_form, order)
    if related:
        data_form.client_id.choices = [choice for choice in data_form.client_id.choices if choice[0] == order.client_id]
    movement = STATUS_MOVEMENTS.get(order.workshop_status)
    status_stamp = (getattr(order, movement + '_at') if movement else None) or order.status_changed_at
    status_time = status_stamp.replace(tzinfo=timezone.utc).astimezone(WORKSHOP_ZONE).time() if status_stamp else None
    status_form = StatusForm(formdata=None, status=order.workshop_status,
        status_date=order.flow_status_date or today(), status_time=status_time, version=str(order.version))
    status_form.status.choices = [(x, x) for x in STATUSES if x not in ('Faturado', 'Recebido')]
    forms = {}
    for item in order.items:
        cls = ServiceForm if item.kind == 'servico' else ItemForm
        form = cls(formdata=None, obj=item, version=str(order.version))
        if item.kind == 'servico':
            form.service_type.data = item.description
            form.activities_text.data = '\n'.join(item.activities)
        forms[item.id] = form
    forms.update(edit_forms or {})
    return render_template('order.html', order=order, related_order=related,
        data_form=data_form, cover_form=cover_form or CoverForm(formdata=None, version=str(order.version)),
        status_form=status_form, finalized_form=FinalizedForm(formdata=None, finalized=order.finalized, version=str(order.version)),
        item_form=ItemForm(formdata=None, version=str(order.version)),
        service_form=service_form or ServiceForm(formdata=None, version=str(order.version)), edit_forms=forms,
        photo_form=PhotoForm(formdata=None, version=str(order.version)),
        photos_enabled=bool(current_app.config['CLOUDINARY_URL']))


@web.get('/ordens/<int:ident>')
@admin_required
def order_detail(ident):
    order=get_order(ident,options=[db.joinedload(Order.vehicle),db.joinedload(Order.client),selectinload(Order.items),selectinload(Order.checks),selectinload(Order.photos),selectinload(Order.events).joinedload(Event.user)])
    return render_order(order)


@web.post('/ordens/<int:ident>/dados')
@admin_required
def order_data(ident):
    order = get_order(ident)
    mutable(order)
    form = OrderForm()
    order_choices(form, order)
    if linked_order(order):
        form.client_id.choices = [choice for choice in form.client_id.choices if choice[0] == order.client_id]
    if form.validate_on_submit() and validate_order(form, order):
        old_entry = order.entry_date
        order.number = (form.number.data or order.number).strip().upper()
        populate_order(form, order)
        order.workshop_due_date = form.workshop_due_date.data
        # Keep entry date and its timeline record consistent when edited in Dados.
        if old_entry != order.entry_date:
            if order.entry_date:
                stamp = order.entered_at or utcnow()
                local = stamp.replace(tzinfo=timezone.utc).astimezone(WORKSHOP_ZONE)
                order.entered_at = datetime.combine(order.entry_date, local.time(), tzinfo=WORKSHOP_ZONE).astimezone(timezone.utc).replace(tzinfo=None)
            else:
                order.entered_at = None
        event(order, 'Dados da OS atualizados.')
        db.session.commit()
        flash('Dados salvos.', 'success')
        return redirect(url_for('web.order_detail', ident=ident))
    return render_order(order, data_form=form), 400


@web.post('/ordens/<int:ident>/capa')
@admin_required
def order_cover_update(ident):
    order = get_order(ident)
    mutable(order)
    form = CoverForm()
    if form.remove_cover.data:
        form.cover_file.data = None
    if form.validate_on_submit():
        if not form.cover_file.data and not form.remove_cover.data:
            form.cover_file.errors.append('Selecione uma imagem para a capa.')
        elif prepare_image('cover', form.cover_file):
            save_image(order, 'cover', form.cover_file, form.remove_cover.data)
            event(order, 'Capa do veículo removida.' if form.remove_cover.data and not form.cover_file.data else 'Capa do veículo atualizada.')
            db.session.commit()
            flash('Capa atualizada. As fotos do atendimento foram preservadas.', 'success')
            return redirect(url_for('web.order_detail', ident=ident))
    return render_order(order, cover_form=form), 400


def record_status(order,target,day=None,reference=''):
    stamp=utcnow();day=day or today();previous=order.status
    if target=='Aguardando avaliação':order.entered_at=stamp
    prefix=STATUS_MOVEMENTS.get(target)
    if prefix:
        setattr(order,prefix+'_date',day);setattr(order,prefix+'_at',stamp)
    # Preserve other movement records. A selection never clears another step.
    if target not in ('Faturado', 'Recebido'):
        order.status=target;order.status_changed_at=stamp
    message = (f'Financeiro: {target}. Data: {day:%d/%m/%Y}.' if target in ('Faturado', 'Recebido')
               else f'Status: {previous} → {target}.')
    event(order,message+(f' Observação: {reference}' if reference else ''))

@web.post('/ordens/<int:ident>/fluxo')
@login_required
def order_flow(ident):
    order=get_order(ident);form=FlowForm()
    if current_user.role == 'admin':
        configure_flow_correction(form)
    if not form.validate_on_submit():abort(400,description='Confira a etapa selecionada.')
    mutable(order)
    action=form.action.data;reference=(form.reference.data or '').strip()
    if action == ROLLBACK_FLOW[0]:
        if current_user.role != 'admin':
            abort(403)
        if not rollback_order_flow(order, form.corrected_status.data, reference):
            return redirect(url_for('web.order_detail', ident=ident))
    elif action in FLOW_CORRECTIONS:
        if current_user.role != 'admin':
            abort(403)
        removed_status, field, label = FLOW_CORRECTIONS[action]
        corrected_status = form.corrected_status.data
        previous = order.status
        if (corrected_status or previous) == removed_status:
            flash('Selecione o status correto para desfazer a movimentação atual.', 'error')
            return redirect(url_for('web.order_detail', ident=ident))
        date_field, time_field = field + '_date', field + '_at'
        if not (getattr(order, date_field) or getattr(order, time_field)):
            flash('Essa movimentação já está sem registro.', 'error')
            return redirect(url_for('web.order_detail', ident=ident))
        setattr(order, date_field, None)
        setattr(order, time_field, None)
        change = ''
        if corrected_status and corrected_status != previous:
            order.status = corrected_status
            order.status_changed_at = utcnow()
            change = f' Status corrigido: {previous} → {corrected_status}.'
        event(order, f'Movimentação corrigida: registro de {label} removido.' + change
              + (f' Observação: {reference}' if reference else ''))
    else:
        target={'approve':'Aprovado','invoice':'Faturado','receive':'Recebido'}[action]
        record_status(order,target,form.action_date.data,reference)
    db.session.commit();flash('Fluxo atualizado.','success')
    return redirect(url_for('web.order_detail',ident=ident))

FLOW_STEPS = {
    'entry': ('Entrada', 'entry_date', 'entered_at', 'Aguardando avaliação'),
    'approved': ('Aprovação', 'approved_date', 'approved_at', 'Aprovado'),
    'started': ('Em serviço', 'started_date', 'started_at', 'Em serviço'),
    'ready': ('Pronto', 'ready_date', 'ready_at', 'Pronto para entrega'),
    'delivered': ('Entregue', 'delivered_date', 'delivered_at', 'Entregue'),
    'invoiced': ('Faturado', 'invoiced_date', 'invoiced_at', None),
    'received': ('Recebido', 'received_date', 'received_at', None),
}


@web.post('/ordens/<int:ident>/etapas/<step>')
@admin_required
def order_step(ident, step):
    if step not in FLOW_STEPS:
        abort(404)
    order = get_order(ident)
    form = FlowStepForm()
    if not form.validate_on_submit() or (form.action.data == 'save' and not form.date.data):
        abort(400, description='Confira a data e o horário (00:00 a 23:59:59), ou selecione Neutro.')
    mutable(order)
    label, date_field, time_field, status = FLOW_STEPS[step]
    old_day = getattr(order, date_field)
    old_stamp = getattr(order, time_field)
    if form.action.data == 'clear':
        setattr(order, date_field, None)
        setattr(order, time_field, None)
        message = f'Etapa {label}: marcação apagada (neutro).'
    else:
        # Entry date is also used by the order's existing date constraint.
        if step == 'entry' and order.due_date and form.date.data > order.due_date:
            abort(400, description='A entrada não pode ser posterior ao prazo de entrega.')
        stamp = workshop_timestamp(form.date.data, form.time.data, old_stamp)
        setattr(order, date_field, form.date.data)
        setattr(order, time_field, stamp)
        local = stamp.replace(tzinfo=timezone.utc).astimezone(WORKSHOP_ZONE)
        message = f'Etapa {label}: data definida para {form.date.data:%d/%m/%Y}. Horário: {local:%H:%M:%S} (Brasília).'
    if status or order.status in ('Faturado', 'Recebido'):
        # Operational progress depends on marked workshop steps, never finance.
        remaining = [(target, getattr(order, time))
                     for _, day, time, target in FLOW_STEPS.values()
                     if target and (getattr(order, day) or getattr(order, time))]
        order.status = remaining[-1][0] if remaining else 'Aguardando avaliação'
        order.status_changed_at = (remaining[-1][1] if remaining else None) or utcnow()
    if old_day:
        message += f' Data anterior: {old_day:%d/%m/%Y}.'
    if old_stamp:
        old_local = old_stamp.replace(tzinfo=timezone.utc).astimezone(WORKSHOP_ZONE)
        message += f' Registro anterior: {old_local:%d/%m/%Y %H:%M:%S}.'
    event(order, message)
    db.session.commit()
    flash('Etapa atualizada.', 'success')
    return redirect(url_for('web.order_detail', ident=ident))


@web.post('/ordens/<int:ident>/finalizado')
@admin_required
def order_finalize(ident):
    order = get_order(ident)
    form = FinalizedForm()
    if not form.validate_on_submit():
        abort(400)
    mutable(order)
    order.finalized = form.finalized.data
    event(order, 'Atendimento finalizado: removido do painel.' if order.finalized
          else 'Finalização desmarcada. A exibição no painel depende de não haver entrega ou cancelamento.')
    db.session.commit()
    flash('Finalização atualizada.', 'success')
    return redirect(url_for('web.order_detail', ident=ident))


@web.post('/ordens/<int:ident>/status')
@login_required
def order_status(ident):
    order=get_order(ident);form=StatusForm();form.status.choices=[(x,x) for x in STATUSES]
    if not form.validate_on_submit():abort(400,description='Confira o status selecionado.')
    mutable(order)
    target=form.status.data
    if 'status_date' in request.form:
        if current_user.role != 'admin':
            abort(403)
        if not form.status_date.data:
            flash('Selecione a data do status.', 'error')
            return redirect(url_for('web.order_detail', ident=ident))
        save_exact_status(order, target, form.status_date.data, form.status_time.data)
    else:
        day=form.delivered_date.data if target=='Entregue' else None
        record_status(order,target,day)
    db.session.commit();flash('Fluxo atualizado.','success')
    return redirect(url_for('web.order_detail',ident=ident))

@web.post('/ordens/<int:ident>/checklist')
@login_required
def checklist(ident):
    order=get_order(ident);mutable(order)
    stage=request.form.get('stage')
    if stage not in ['entrada','saida']:abort(400)
    for check in order.checks:
        if check.stage!=stage:continue
        result=request.form.get(f'result_{check.id}','pendente');notes=request.form.get(f'notes_{check.id}','').strip()
        if result not in (['pendente','ok','avaria','na'] if stage=='entrada' else ['pendente','ok']) or len(notes)>500:abort(400)
        check.result=result;check.notes=notes
    event(order,f'Checklist de {"entrada" if stage=="entrada" else "entrega"} atualizado.');db.session.commit()
    flash('Checklist salvo.','success');return redirect(url_for('web.order_detail',ident=ident))

def service_title(value):
    value = (value or '').strip()
    return {'refrigeracao': 'Refrigeração', 'estrutura': 'Estrutura'}.get(value, value)


def service_category(title):
    return {'Refrigeração': 'refrigeracao', 'Estrutura': 'estrutura'}.get(title, 'personalizado')


def save_service_fields(item, form):
    # Do not overwrite an existing field when an older client omits it.
    if 'materials' in request.form:
        item.materials = form.materials.data or ''
    if 'service_notes' in request.form:
        item.service_notes = form.service_notes.data or ''
    if 'used_parts' in request.form:
        item.used_parts = form.used_parts.data or ''
    if 'activities_text' in request.form:
        item.activities_json = json.dumps([line for line in (form.activities_text.data or '').splitlines() if line.strip()], ensure_ascii=False)
    elif any(key.startswith('activities-') for key in request.form):
        item.activities_json = json.dumps([row for row in form.activities.data if row and row.strip()], ensure_ascii=False)


@web.post('/ordens/<int:ident>/servicos')
@login_required
def service_add(ident):
    order=get_order(ident);mutable(order);form=ServiceForm()
    if not form.validate_on_submit():
        return render_order(order, service_form=form), 400
    title = service_title(form.service_type.data)
    service_type = service_category(title)
    item=Item(order=order,kind='servico',service_type=service_type,description=title,
              used_parts=(form.used_parts.data or '').strip(),responsible=(form.responsible.data or '').strip(),
              quantity=1,unit_price=Decimal('0'),done=False)
    save_service_fields(item, form)
    db.session.add(item);event(order,f'Serviço {title} cadastrado.');db.session.commit()
    flash('Serviço salvo.','success');return redirect(url_for('web.order_detail',ident=ident))

@web.post('/ordens/<int:ident>/itens')
@login_required
def item_add(ident):
    order=get_order(ident);mutable(order);form=ItemForm()
    if not form.validate_on_submit():
        flash('Confira descrição, quantidade e valor do item.','error');return redirect(url_for('web.order_detail',ident=ident))
    item=Item(order=order);form.populate_obj(item)
    event(order,f'Adicionado {"serviço" if item.kind=="servico" else "peça"}: {item.description}.');db.session.add(item);db.session.commit()
    flash('Item adicionado.','success');return redirect(url_for('web.order_detail',ident=ident))

@web.route('/ordens/<int:ident>/itens/<int:item_id>/editar',methods=['GET','POST'])
@login_required
def item_edit(ident,item_id):
    order=get_order(ident);item=db.get_or_404(Item,item_id)
    if item.order_id!=ident:abort(404)
    if request.method == 'GET':
        return redirect(url_for('web.order_detail', ident=ident, tab='items-panel'))
    if item.service_type or (item.kind == 'servico' and 'service_type' in request.form):
        form=ServiceForm(obj=item)
        if request.method == 'GET':
            form.version.data = str(order.version)
            form.service_type.data = item.description
        if form.validate_on_submit():
            mutable(order)
            item.description = service_title(form.service_type.data)
            item.service_type = service_category(item.description)
            save_service_fields(item, form)
            item.responsible=(form.responsible.data or '').strip()
            event(order,f'Serviço atualizado: {item.description}.');db.session.commit()
            flash('Serviço salvo.','success');return redirect(url_for('web.order_detail',ident=ident))
        return render_order(order, edit_forms={item.id: form}), 400
    form=ItemForm(obj=item)
    if request.method=='GET':form.version.data=str(order.version)
    if form.validate_on_submit():
        mutable(order)
        proposed=(form.quantity.data*form.unit_price.data).quantize(Decimal('0.01'),rounding=ROUND_HALF_UP)
        keep_discount_valid(order,order.subtotal()-item.total+proposed)
        form.populate_obj(item);event(order,f'Item atualizado: {item.description}.');db.session.commit()
        flash('Item atualizado.','success');return redirect(url_for('web.order_detail',ident=ident))
    return render_order(order, edit_forms={item.id: form}), 400

@web.post('/ordens/<int:ident>/itens/<int:item_id>/acao')
@login_required
def item_action(ident,item_id):
    order=get_order(ident);mutable(order);item=db.session.get(Item,item_id)
    if item is None:abort(404,description='Este serviço já foi excluído ou não está mais disponível. Atualize a OS.')
    if item.order_id!=ident:abort(404)
    action=request.form.get('action')
    if action=='remove':
        keep_discount_valid(order,order.subtotal()-item.total)
        event(order,f'Item removido: {item.description}.');db.session.delete(item)
    elif action=='toggle':
        item.done=not item.done;event(order,f'Item {"concluído" if item.done else "reaberto"}: {item.description}.')
    else:abort(400)
    db.session.commit();return redirect(url_for('web.order_detail',ident=ident))

@web.post('/ordens/<int:ident>/fotos')
@login_required
@limiter.limit('200 per hour')
def photo_add(ident):
    order=get_order(ident);mutable(order)
    if not current_app.config['CLOUDINARY_URL']:
        flash('Configure o armazenamento de fotos para habilitar os anexos.','error');return redirect(url_for('web.order_detail',ident=ident))
    if len(request.files.getlist('file')) > 1:
        abort(400, description='Envie as fotos pela seleção múltipla com o JavaScript ativado.')
    form=PhotoForm()
    if not form.validate_on_submit():abort(400)
    from PIL import Image, UnidentifiedImageError
    import cloudinary
    import cloudinary.uploader
    file=form.file.data
    try:
        img=Image.open(file.stream)
        if img.format not in ['JPEG','PNG','WEBP'] or img.width*img.height>25000000:raise ValueError()
        img.verify();file.stream.seek(0)
    except (UnidentifiedImageError,OSError,ValueError,Image.DecompressionBombError):
        flash('Envie uma imagem JPEG, PNG ou WebP válida, com até 25 megapixels.','error');return redirect(url_for('web.order_detail',ident=ident))
    configure_photos()
    try:
        uploaded=cloudinary.uploader.upload(io.BytesIO(form.file.optimized),folder=f'easy-servicos/os-{ident}',type='authenticated',resource_type='image',allowed_formats=['jpg','jpeg','png','webp'],timeout=30)
    except Exception:
        current_app.logger.warning('Falha no envio da foto para o armazenamento externo.')
        flash('Não foi possível enviar a foto. Tente novamente.','error');return redirect(url_for('web.order_detail',ident=ident))
    db.session.add(Photo(order=order,public_id=uploaded['public_id'],format=uploaded['format'],stage=form.stage.data,caption=form.caption.data))
    event(order,f'Foto de {form.stage.data} anexada.');
    try:db.session.commit()
    except Exception:
        db.session.rollback()
        try:cloudinary.uploader.destroy(uploaded['public_id'],type='authenticated',resource_type='image')
        except Exception:current_app.logger.warning('Falha ao limpar foto órfã.')
        raise
    flash('Foto anexada.','success');return redirect(url_for('web.order_detail',ident=ident))

@web.route('/fotos/<int:ident>/editar', methods=['GET', 'POST'])
@admin_required
def photo_edit(ident):
    photo = db.get_or_404(Photo, ident)
    order = photo.order
    if order.deleted_at:
        abort(404)

    form = PhotoEditForm(obj=photo)
    back = url_for('web.order_detail', ident=order.id)
    if request.method == 'GET':
        form.version.data = str(order.version)
    if form.validate_on_submit():
        mutable(order)
        if prepare_image('anexos', form.file):
            new_public_id = None
            if form.file.reference:
                new_public_id = image_public_id('anexos', form.file.reference)
                photo.public_id = new_public_id
                photo.format = 'webp'
            photo.stage = form.stage.data
            photo.caption = (form.caption.data or '').strip()
            event(order, 'Foto anexada substituída.' if new_public_id else 'Dados da foto anexada atualizados.')
            try:
                db.session.commit()
            except Exception:
                db.session.rollback()
                if new_public_id:
                    from cloudinary.uploader import destroy
                    try:
                        destroy(new_public_id, type='authenticated', resource_type='image')
                    except Exception:
                        current_app.logger.warning('Falha ao limpar a foto substituta após erro ao salvar.')
                raise
            flash('Foto atualizada.', 'success')
            return redirect(back)

    return render_template('photo_edit.html', form=form, photo=photo, back=back,
                           photos_enabled=bool(current_app.config['CLOUDINARY_URL']))


@web.post('/fotos/<int:ident>/excluir')
@admin_required
def photo_delete(ident):
    photo = db.get_or_404(Photo, ident)
    order = get_order(photo.order_id)
    mutable(order)
    public_id = photo.public_id
    db.session.delete(photo)
    event(order, 'Foto anexada excluída.')
    db.session.commit()
    if current_app.config.get('CLOUDINARY_URL'):
        try:
            import cloudinary.uploader
            configure_photos()
            cloudinary.uploader.destroy(public_id, type='authenticated', resource_type='image')
        except Exception:
            current_app.logger.warning('Foto removida da OS; limpeza no Cloudinary pendente.')
    flash('Foto excluída.', 'success')
    return redirect(url_for('web.order_detail', ident=order.id))


@web.get('/fotos/<int:ident>')
@login_required
def photo_view(ident):
    photo=db.get_or_404(Photo,ident)
    if photo.order.deleted_at:abort(404)
    if not current_app.config['CLOUDINARY_URL']:abort(404)
    import cloudinary
    import cloudinary.utils
    import requests
    configure_photos()
    url=cloudinary.utils.private_download_url(photo.public_id,photo.format,resource_type='image',type='authenticated',expires_at=int(datetime.now().timestamp())+60,attachment=False)
    try:
        response=requests.get(url,timeout=20)
        response.raise_for_status()
        mime=response.headers.get('Content-Type','').split(';')[0]
        if mime not in ['image/jpeg','image/png','image/webp']:abort(502)
        if request.args.get('thumb') == '1':
            from PIL import Image, ImageOps, UnidentifiedImageError
            try:
                with Image.open(io.BytesIO(response.content)) as image:
                    if image.width * image.height > 25_000_000: abort(502)
                    image = ImageOps.exif_transpose(image)
                    image.thumbnail((480, 480))
                    output = io.BytesIO()
                    image.convert('RGB').save(output, 'WEBP', quality=76)
                    output.seek(0)
                return send_file(output, mimetype='image/webp')
            except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
                abort(502)
        return send_file(io.BytesIO(response.content),mimetype=mime)
    except requests.RequestException:abort(502)

@web.get('/relatorios')
@login_required
def reports():
    page=db.paginate(filtered_orders(),per_page=30,error_out=False)
    # Aggregate all filtered records, not just the current page.
    ids=filtered_orders().with_only_columns(Order.id).order_by(None).subquery()
    item_total=db.session.execute(db.select(Item.kind,func.sum(func.round(Item.quantity*Item.unit_price,2))).where(Item.order_id.in_(db.select(ids.c.id))).group_by(Item.kind)).all()
    totals={kind:Decimal(str(value)).quantize(Decimal('0.01')) for kind,value in item_total};discount=db.session.scalar(db.select(func.sum(Order.discount)).where(Order.id.in_(db.select(ids.c.id)))) or Decimal('0')
    labor=totals.get('servico',Decimal('0'));parts=totals.get('peca',Decimal('0'))
    return render_template('reports.html',page=page,labor=labor,parts=parts,discount=discount,total=labor+parts-discount,q=request.args.get('q',''),status=request.args.get('status',''))

def safe_cell(value):
    if isinstance(value,str) and value.lstrip().startswith(('=','+','-','@')):return "'"+value
    return value

@web.get('/relatorios/exportar')
@login_required
def report_export():
    from openpyxl import Workbook
    rows=db.session.scalars(filtered_orders().options(selectinload(Order.checks)).limit(10001)).all()
    if len(rows)>10000:abort(400,description='Filtre o período para exportar até 10 mil OS.')
    book=Workbook();sheet=book.active;sheet.title='Ordens de serviço'
    sheet.append(['OS','Cliente','Placa','Frota','Entrada','Previsão entrega','Entrega real','Status','Serviços','Peças','Desconto','Total','Aprovação','Início do serviço','Pronto','Faturamento','Recebimento','Etapa do fluxo','Registro da entrada','Registro da aprovação','Registro do início','Registro pronto','Registro da saída','Registro do faturamento','Registro do recebimento','Último movimento de status','Financeiro','Finalizado','Prazo equipe'])
    items=book.create_sheet('Serviços e peças');items.append(['OS','Tipo','Descrição','Quantidade','Valor unitário','Total','Responsável','Concluído','Tipo de serviço','Peças utilizadas','Serviços a executar','Peças e materiais','Observações do serviço'])
    checks=book.create_sheet('Checklist');checks.append(['OS','Etapa','Item','Resultado','Observações'])
    for order in rows:
        sheet.append([safe_cell(x) for x in [order.number,order.client.name,order.plate,order.fleet,order.entry_date,order.due_date,order.delivered_date,order.workshop_status,order.subtotal('servico'),order.subtotal('peca'),order.discount,order.total,order.approved_date,order.started_date,order.ready_date,order.invoiced_date,order.received_date,order.flow_label,*[current_app.jinja_env.filters['localtime'](stamp) if stamp else '' for stamp in [order.entered_at,order.approved_at,order.started_at,order.ready_at,order.delivered_at,order.invoiced_at,order.received_at,order.status_changed_at]],order.finance_label,'Sim' if order.finalized else 'Não',order.workshop_due_date]])
        for item in order.items:items.append([safe_cell(x) for x in [order.number,item.kind,item.description,item.quantity,item.unit_price,item.total,item.responsible,'Sim' if item.done else 'Não',item.service_type or '',item.used_parts or '', '\n'.join(item.activities),item.materials or '',item.service_notes or '']])
        for check in order.checks:checks.append([safe_cell(x) for x in [order.number,check.stage,check.label,check.result,check.notes]])
    from openpyxl.styles import Font, PatternFill
    for ws in book:
        ws.freeze_panes='A2';ws.auto_filter.ref=ws.dimensions
        for cell in ws[1]:cell.font=Font(bold=True,color='FFFFFF');cell.fill=PatternFill('solid',fgColor='125B75')
        for col in ws.columns:
            width=min(55,max(16,max(len(str(c.value or '')) for c in col)+2));ws.column_dimensions[col[0].column_letter].width=width
            for cell in col[1:]:
                if isinstance(cell.value,date):cell.number_format='dd/mm/yyyy'
        money_cols=[9,10,11,12] if ws==sheet else [5,6] if ws==items else []
        for n in money_cols:
            for col in ws.iter_cols(min_col=n,max_col=n,min_row=2):
                for cell in col:cell.number_format='"R$" #,##0.00'
    output=io.BytesIO();book.save(output);output.seek(0)
    return send_file(output,as_attachment=True,download_name=f'relatorio-servicos-{today()}.xlsx',mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

@web.get('/ordens/<int:ident>/checklist-oficina')
@admin_required
def order_mechanic_checklist(ident):
    order = get_order(ident, options=[db.joinedload(Order.vehicle),
        db.joinedload(Order.client), selectinload(Order.items)])
    return render_template('mechanic_checklist.html', order=order,
        services=[item for item in order.items if item.kind == 'servico'],
        parts=[item for item in order.items if item.kind == 'peca'])


@web.get('/ordens/<int:ident>/ordem-compra')
@admin_required
def order_purchase(ident):
    order = get_order(ident, options=[db.joinedload(Order.vehicle),
        db.joinedload(Order.client), selectinload(Order.items)])
    materials = []
    for item in order.items:
        # The old used_parts field can contain service instructions. Only use
        # explicitly separated materials and actual part records here.
        if item.kind == 'peca':
            materials.append({'description': item.description, 'quantity': item.quantity})
        for line in (item.materials or '').splitlines():
            if line.strip():
                materials.append({'description': line, 'quantity': None})
    return render_template('purchase_order.html', order=order, materials=materials)


@web.get('/ordens/<int:ident>/imprimir')
@login_required
def order_print(ident):
    return render_template('print.html',order=get_order(ident,options=[db.joinedload(Order.vehicle),db.joinedload(Order.client),selectinload(Order.items),selectinload(Order.checks)]))

@web.get('/usuarios')
@admin_required
def users():
    return render_template('users.html',users=db.session.scalars(db.select(User).order_by(User.name)).all())

@web.route('/usuarios/novo',methods=['GET','POST'])
@web.route('/usuarios/<int:ident>/editar',methods=['GET','POST'])
@admin_required
def user_form(ident=None):
    obj=db.get_or_404(User,ident) if ident else User()
    form=UserForm(obj=obj if ident else None)
    if not ident:form.password.label.text='Senha (mínimo 6 caracteres)'
    if form.validate_on_submit():
        username=form.username.data.strip().lower()
        if not ident and not form.password.data:form.password.errors.append('Defina a senha inicial.')
        elif db.session.scalar(db.select(User).where(User.username==username,User.id!=(ident or 0))):form.username.errors.append('Usuário já existe.')
        elif ident==current_user.id and (not form.active.data or form.role.data!='admin'):
            form.role.errors.append('Você não pode remover seu próprio acesso de administrador.')
        else:
            changed=ident and (obj.role!=form.role.data or obj.active!=form.active.data or bool(form.password.data))
            obj.username=username;obj.name=form.name.data.strip();obj.role=form.role.data;obj.active=form.active.data
            if form.password.data:obj.set_password(form.password.data);obj.failures=0;obj.locked_until=None
            if changed:obj.session_version+=1
            db.session.add(obj);db.session.commit()
            if ident==current_user.id and changed:login_user(obj)
            flash('Usuário salvo.','success');return redirect(url_for('web.users'))
    return render_template('form.html',form=form,title='Editar usuário' if ident else 'Novo usuário',back=url_for('web.users'))


@web.get('/sw.js')
@limiter.exempt
def service_worker():
    response=current_app.send_static_file('sw.js')
    response.headers['Service-Worker-Allowed']='/'
    response.headers['Cache-Control']='no-cache'
    return response

@web.get('/instalar')
@login_required
def install():
    return render_template('install.html')


