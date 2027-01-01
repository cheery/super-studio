"""Modular mixins backing `ui.gesso_app.GessoStudioApp`."""
from .audio import GessoAudioMixin
from .cartridge_browser import GessoCartridgeBrowserMixin
from .chrome import GessoChromeMixin
from .counterpoint import GessoCounterpointMixin
from .editors_extra import GessoExtraEditorsMixin
from .gesture_draw import GessoGestureDrawMixin
from .handlers_editors import GessoEditorHandlersMixin
from .handlers_input import GessoInputHandlersMixin
from .handlers_mix import GessoMixHandlersMixin
from .harmony_lab import GessoHarmonyLabMixin
from .lab import GessoLabMixin
from .midi_mic import GessoMidiMicMixin
from .phrase_score import GessoPhraseScoreMixin
from .proc_fx_editor import GessoProcFxEditorMixin
from .projects_modal import GessoProjectsModalMixin
from .rekey_modal import GessoRekeyModalMixin
from .sampler_editor import GessoSamplerEditorMixin
from .score_roll import GessoScoreRollMixin
from .song_form_modal import GessoSongFormMixin
from .take_editor import GessoTakeEditorMixin
from .tonality_compass import GessoTonalityCompassMixin
from .track_compose import GessoTrackComposeMixin
from .track_mixer import GessoTrackMixerMixin
from .track_recipes import GessoTrackRecipesMixin
from .variations import GessoVariationsMixin
from .zen_transport import GessoZenTransportMixin

__all__ = [
    "GessoAudioMixin",
    "GessoCartridgeBrowserMixin",
    "GessoChromeMixin",
    "GessoCounterpointMixin",
    "GessoEditorHandlersMixin",
    "GessoExtraEditorsMixin",
    "GessoGestureDrawMixin",
    "GessoInputHandlersMixin",
    "GessoHarmonyLabMixin",
    "GessoLabMixin",
    "GessoMidiMicMixin",
    "GessoMixHandlersMixin",
    "GessoPhraseScoreMixin",
    "GessoProcFxEditorMixin",
    "GessoProjectsModalMixin",
    "GessoRekeyModalMixin",
    "GessoSamplerEditorMixin",
    "GessoScoreRollMixin",
    "GessoSongFormMixin",
    "GessoTakeEditorMixin",
    "GessoTonalityCompassMixin",
    "GessoTrackComposeMixin",
    "GessoTrackMixerMixin",
    "GessoTrackRecipesMixin",
    "GessoVariationsMixin",
    "GessoZenTransportMixin",
]
