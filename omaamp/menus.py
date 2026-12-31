"""Small Gio menu models. Native accelerators are displayed by GtkPopoverMenu."""
from dataclasses import dataclass
from typing import Callable

from gi.repository import Gdk, Gio, GLib, GObject, Gtk

OWN = ((Gtk.Button, "clicked"), (Gtk.CheckButton, "toggled"), (Gtk.Range, "value-changed"), (Gtk.Switch, "notify"),
       (Gtk.DropDown, "notify"), (Gtk.Entry, "activate"))


def release(widget) -> None:
    """Forget the handlers in a widget tree that is thrown away.

    A handler that reaches back to its widget is a loop through GTK that Python's collector cannot see:
    without this the tree, its pictures and everything it points to stay in memory for good.
    """
    for kind, signal in OWN:
        if isinstance(widget, kind):
            GObject.signal_handlers_disconnect_matched(widget, GObject.SignalMatchType.ID,
                                                       GObject.signal_lookup(signal, widget), 0, None, None, None)
    child = widget.get_first_child()
    while child:
        release(child)
        child = child.get_next_sibling()


@dataclass
class Item:
    label: str
    callback: Callable
    checked: bool | None = None
    radio: str = ""
    accel: str = ""
    enabled: bool = True


@dataclass
class Section:
    label: str
    items: list


@dataclass
class Submenu(Section):
    pass


def sections(entries) -> list:
    """Any menu, at any depth, may use the short tuple form, None for a divider and a string for a heading."""
    if not any(entry is None or isinstance(entry, (tuple, str)) for entry in entries):
        return entries
    out = [Section("", [])]
    for entry in entries:
        if entry is None:
            out.append(Section("", []))
        elif isinstance(entry, str):
            out.append(Section(entry.lstrip("#"), []))
        else:
            out[-1].items.append(Item(*entry) if isinstance(entry, tuple) else entry)
    return [s for s in out if s.items]


def build(entries, close=lambda: None):
    group = Gio.SimpleActionGroup()
    radios = {}
    callbacks = {}

    def invoke(action, target):
        state = action.get_state()
        value = target.unpack() if target else None
        if target:
            action.set_state(target)
        elif state is not None:
            action.set_state(GLib.Variant("b", not state.unpack()))
        cb = callbacks[(action.get_name(), value)]
        close()
        GLib.idle_add(lambda: (cb(), GLib.SOURCE_REMOVE)[1])

    def menu(items):
        model = Gio.Menu()
        for item in sections(items):
            if isinstance(item, Submenu):
                model.append_submenu(item.label, menu(item.items))
                continue
            if isinstance(item, Section):
                model.append_section(item.label or None, menu(item.items))
                continue
            name = f"item{len(callbacks)}"
            target = None
            if item.radio:
                target = name
                if item.radio in radios:
                    name = radios[item.radio]
                else:
                    radios[item.radio] = name
            action = group.lookup_action(name)
            if action is None:
                if item.radio:
                    action = Gio.SimpleAction.new_stateful(name, GLib.VariantType.new("s"), GLib.Variant("s", ""))
                elif item.checked is not None:
                    action = Gio.SimpleAction.new_stateful(name, None, GLib.Variant("b", item.checked))
                else:
                    action = Gio.SimpleAction.new(name, None)
                action.set_enabled(item.enabled)
                action.connect("activate", invoke)
                group.add_action(action)
            row = Gio.MenuItem.new(item.label, None)
            variant = GLib.Variant("s", target) if target else None
            if item.radio and item.checked:
                action.set_state(variant)
            row.set_action_and_target_value("m." + name, variant)
            if item.accel:
                row.set_attribute_value("accel", GLib.Variant("s", item.accel))
            model.append_item(row)
            callbacks[name, target] = item.callback
        return model

    return menu(entries), group


def popup_menu(parent, x, y, entries):
    shown = []  # the popover, only until it closes: its actions must not keep it
    model, group = build(entries, lambda: shown and shown[0].popdown())
    pop = Gtk.PopoverMenu.new_from_model(model)
    pop.insert_action_group("m", group)
    pop.add_css_class("omaamp")
    pop.set_has_arrow(False)
    pop.set_parent(parent)
    rect = Gdk.Rectangle()
    rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
    pop.set_pointing_to(rect)
    shown.append(pop)

    def closed(p):
        shown.clear()
        GLib.idle_add(lambda: (p.insert_action_group("m", None), p.unparent(), GLib.SOURCE_REMOVE)[-1])

    pop.connect("closed", closed)
    pop.popup()
    pop.child_focus(Gtk.DirectionType.TAB_FORWARD)
    return pop
