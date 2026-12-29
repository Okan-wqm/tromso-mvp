"""What the data map (core.datamap) cannot read from the code, for the store's tables: the dialogs of Operations ›
Storage write them through the services, and its page and the item and lot pages show them. The reorder levels are a
row list of the Storage locations tab and come from the code."""
from core.datamap import Screen, computed, elsewhere, no, system
from farm.forms.stock import VoidForm

from . import forms, views

LEDGER = 'a ledger is never edited: a mistake is voided and recorded again'
DIALOGS = (views.receive, views.departure, views.count)
READ = (views.storage, views.item_page, views.lot_page)

SCREENS = {
    'ReorderLevel': Screen(fills={'product': 'item'}),
    'InventoryItem': Screen(
        create=(views.receive, views.count, 'inventory:storagelocation_reorder'),
        edit=no('an item is its link to a feed or a medicine and its unit: made the first time the product is stored, '
                'never edited (a medicine stocked in the wrong unit, every line voided, is retired by the next delivery '
                'in its right unit)'),
        delete=no('an item stays: its lots, lines and reorder levels point at it'),
        read=(views.storage, views.item_page),
        note='The person never picks an item, they pick a feed or a medicine: a delivery, a count\'s found row or a '
             'reorder level makes its item when it has none; a medicine\'s unit (kg or L) is asked then, a feed\'s is '
             'kg.',
        forms=(forms.ReceiptLineForm, forms.FoundLotForm),
        fills={'product': ('feed', 'medicine')},
    ),
    'InventoryLot': Screen(
        create=(views.receive, views.count),
        edit=no(LEDGER),
        delete=(views.void,),
        read=(views.storage, views.lot_page),
        note='A lot is made by the delivery (or the count) that first names it; one left without live lines is voided '
             'with them.',
        forms=(forms.ReceiptLineForm, forms.FoundLotForm),
        fills={'product': 'item', 'lot_number': 'number'},
    ),
    'InventoryOperation': Screen(
        unseen={name: elsewhere('the movement says what was accepted (InventoryOperation.accepted)')
                for name in ('supplier_ack', 'expired_ack', 'no_lot_ack', 'medicine_ack')},
        create=DIALOGS,
        edit=no(LEDGER),
        delete=(views.void,),
        read=(views.storage, views.item_page, views.lot_page),
        forms=(forms.ReceiptForm, forms.IssueForm, forms.WriteOffForm, forms.ReturnForm, forms.TransferForm,
               forms.CountForm, VoidForm),
        fills={'VoidForm.reason': 'void_reason'},
        columns={'kind': computed('which dialog was used: delivery, issue, write-off, return, transfer or count')},
    ),
    'TreatmentDraw': Screen(
        part_of='inventory.InventoryOperation',
        create=(views.take,),
        read=(views.storage, views.lot_page),
        forms=(forms.TakeForm,),
        note='A taking for a treatment: written with its operation by Take from the store, opened from a treatment '
             'whose medicine comes from the store; voided with its operation. Sealed with its treatment: someone who may '
             'not see the treatment never sees the taking (plan/medicine-stock/SPEC.md 2.4).',
        columns={'operation': system('the taking’s operation, an issue for the treatment'),
                 'treatment': system('the treatment the taking is for, from the dialog it was opened from')},
    ),
    'InventoryLine': Screen(
        part_of='inventory.InventoryOperation',
        read=READ,
        forms=(forms.ReceiptLineForm, forms.IssueForm, forms.WriteOffForm, forms.ReturnForm, forms.TransferForm,
               forms.CountLineForm, forms.FoundLotForm),
        fills={'source': ('lot', 'location'), 'destination': 'location'},
        columns={
            'operation': system('the operation the line belongs to'),
            'kind': computed('the kind of line the operation writes: delivered, taken out, moved or counted'),
            'pair': system('ties the out line and the in line of a transfer'),
        },
    ),
}
