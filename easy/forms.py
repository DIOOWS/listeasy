from decimal import Decimal
from flask_wtf import FlaskForm
from flask_wtf.file import FileField, FileRequired
from wtforms import StringField, PasswordField, TextAreaField, SelectField, DateField, TimeField, IntegerField, DecimalField, BooleanField, HiddenField, FieldList
from wtforms.validators import DataRequired, InputRequired, Length, NumberRange, Optional, Regexp

from .media import optimize_upload

IMAGE_ACCEPT = {"accept": "image/jpeg,image/png,image/webp"}

class LoginForm(FlaskForm):
    username = StringField('Usuário', validators=[DataRequired(), Length(max=80)])
    password = PasswordField('Senha', validators=[DataRequired(), Length(max=128)])

class ClientForm(FlaskForm):
    logo_file = FileField('Logo do cliente (opcional)', validators=[optimize_upload(480, True)], render_kw=IMAGE_ACCEPT)
    remove_logo = BooleanField('Remover logo atual')
    name = StringField('Nome / razão social', validators=[DataRequired(), Length(max=150)])
    document = StringField('CPF / CNPJ', validators=[Optional(), Length(max=30)])
    phone = StringField('Telefone / WhatsApp', validators=[Optional(), Length(max=40)])
    email = StringField('E-mail', validators=[Optional(), Length(max=150)])
    address = StringField('Endereço completo', validators=[Optional(), Length(max=300)])
    notes = TextAreaField('Observações', validators=[Optional(), Length(max=5000)])
    active = BooleanField('Cadastro ativo', default=True)

class OrderForm(FlaskForm):
    cover_file = FileField('Foto principal do veículo (opcional)', validators=[optimize_upload(960)], render_kw=IMAGE_ACCEPT)
    remove_cover = BooleanField('Remover foto principal atual')
    number = StringField('Número da OS (vazio = automático)', validators=[Optional(), Length(max=50)])
    client_id = SelectField('Cliente', coerce=int, validators=[InputRequired()])
    plate = StringField('Placa / identificação', validators=[Optional(), Length(max=10)], render_kw={'placeholder':'Ex.: ABC1D23','autocomplete':'off'})
    model = StringField('Marca / modelo', validators=[Optional(), Length(max=120)], render_kw={'placeholder':'Ex.: Fiat Ducato'})
    fleet = StringField('Número da frota (opcional)', validators=[Optional(), Length(max=40)])
    entry_date = DateField('Data de entrada (opcional)', validators=[Optional()])
    due_date = DateField('Prazo de entrega — administrador (opcional)', validators=[Optional()])
    workshop_due_date = DateField('Prazo de entrega — equipe (opcional)', validators=[Optional()])
    mileage = IntegerField('Quilometragem', validators=[Optional(), NumberRange(min=0, max=2147483647)])
    responsible = StringField('Responsável pelo atendimento', validators=[Optional(), Length(max=120)])
    problem = TextAreaField('Problema relatado / solicitação', validators=[Optional(), Length(max=10000)])
    diagnosis = TextAreaField('Diagnóstico', validators=[Optional(), Length(max=10000)])
    notes = TextAreaField('Observações', validators=[Optional(), Length(max=10000)])
    version = HiddenField()

class CoverForm(FlaskForm):
    cover_file = FileField('Selecionar capa', validators=[optimize_upload(960)], render_kw=IMAGE_ACCEPT)
    remove_cover = BooleanField('Remover capa')
    version = HiddenField()

class ItemForm(FlaskForm):
    kind = SelectField('Tipo', choices=[('servico','Serviço'),('peca','Peça / material')])
    description = StringField('Descrição', validators=[DataRequired(), Length(max=200)])
    quantity = DecimalField('Quantidade', places=2, validators=[InputRequired(), NumberRange(min=Decimal('0.01'), max=Decimal('99999999.99'))], default=1)
    unit_price = DecimalField('Valor unitário (R$)', places=2, validators=[InputRequired(), NumberRange(min=0, max=Decimal('9999999999.99'))], default=0)
    responsible = StringField('Profissional / responsável', validators=[Optional(), Length(max=120)])
    done = BooleanField('Serviço concluído / peça utilizada')
    version = HiddenField()

class ServiceForm(FlaskForm):
    service_type = StringField('Tipo de serviço', validators=[Optional(), Length(max=200)], render_kw={'placeholder': 'Ex.: Estrutura e reparos no baú'})
    activities = FieldList(TextAreaField('Atividade', validators=[Optional(), Length(max=5000)]), min_entries=1, max_entries=100)
    activities_text = TextAreaField('Serviços a executar', validators=[Optional(), Length(max=500000)])
    materials = TextAreaField('Peças e materiais', validators=[Optional(), Length(max=5000)])
    service_notes = TextAreaField('Observações', validators=[Optional(), Length(max=5000)])
    used_parts = TextAreaField('Texto anterior — serviços e peças', validators=[Optional(), Length(max=5000)])
    responsible = StringField('Profissional responsável', validators=[Optional(), Length(max=120)], render_kw={'placeholder':'Nome do profissional'})
    version = HiddenField()

class FlowStepForm(FlaskForm):
    action = SelectField('Marcação', choices=[('save', 'Registrar data e horário'), ('clear', 'Neutro / apagar marcação')])
    date = DateField('Data', validators=[Optional()])
    time = TimeField('Horário (opcional)', format=['%H:%M:%S', '%H:%M'], validators=[Optional()], render_kw={'step': '1'})
    version = HiddenField()

class FinalizedForm(FlaskForm):
    finalized = BooleanField('Finalizado')
    version = HiddenField()

class StatusForm(FlaskForm):
    status = SelectField('Status')
    status_date = DateField('Data do status', validators=[Optional()], render_kw={'required': True})
    status_time = TimeField('Horário do status (opcional)', format=['%H:%M:%S', '%H:%M'], validators=[Optional()], render_kw={'step': '1'})
    delivered_date = DateField('Data real da entrega (vazio = hoje)', validators=[Optional()])
    version = HiddenField()

class PhotoMetadataForm(FlaskForm):
    stage = SelectField('Etapa', choices=[('entrada','Entrada'),('servico','Serviço'),('saida','Entrega')])
    caption = StringField('Descrição', validators=[Optional(), Length(max=200)])
    version = HiddenField()


class PhotoForm(PhotoMetadataForm):
    file = FileField('Foto (JPEG, PNG ou WebP, até 8 MB)', validators=[FileRequired(), optimize_upload(2048)])


class PhotoEditForm(PhotoMetadataForm):
    file = FileField('Substituir foto (opcional)', validators=[optimize_upload(2048)], render_kw=IMAGE_ACCEPT)

class FlowForm(FlaskForm):
    action = SelectField('Atualização do fluxo', choices=[
        ('approve', 'Registrar aprovação'),
        ('invoice', 'Registrar faturamento'),
        ('receive', 'Confirmar recebimento integral'),
    ])
    corrected_status = SelectField('Status correto', choices=[('', 'Manter status atual')], validators=[Optional()])
    action_date = DateField('Data da etapa (vazio = hoje)', validators=[Optional()])
    reference = StringField('Referência / observação (opcional)', validators=[Optional(), Length(max=300)])
    version = HiddenField()

class UserForm(FlaskForm):
    username = StringField('Usuário (login)', validators=[DataRequired(), Length(min=3,max=80), Regexp(r'^[a-zA-Z0-9_.-]+$', message='Use letras, números, ponto, hífen ou sublinhado.')])
    name = StringField('Nome', validators=[DataRequired(), Length(max=120)])
    password = PasswordField('Senha (mínimo 6 caracteres; vazio mantém a atual)', validators=[Optional(), Length(min=6,max=128)])
    role = SelectField('Perfil', choices=[('equipe','Equipe'),('admin','Administrador')])
    active = BooleanField('Usuário ativo', default=True)
