import PropTypes from 'prop-types';

const EmptyState = ({
  title = 'No Data Found',
  description = 'There are no records matching your criteria.',
  icon: Icon,
  action,
  actionText = 'Reset Filters',
  onAction,
}) => {
  return (
    <div className="my-4 flex flex-col items-center justify-center border border-dashed border-foreground/30 px-6 py-10 text-center">
      {Icon && (
        <span className="mb-4 grid h-12 w-12 place-items-center border border-foreground/20 bg-background text-foreground">
          <Icon size={20} strokeWidth={1.75} aria-hidden />
        </span>
      )}
      <h3 className="font-sign text-3xl font-extrabold uppercase leading-none text-foreground">{title}</h3>
      <p className="mt-2 max-w-sm text-sm text-muted-foreground">{description}</p>
      {action || (onAction && (
        <button
          type="button"
          onClick={onAction}
          className="mt-5 inline-flex h-10 items-center border border-foreground bg-foreground px-4 text-[13px] font-semibold text-background shadow-label-sm transition-all duration-150 hover:-translate-x-px hover:-translate-y-px hover:shadow-label"
        >
          {actionText}
        </button>
      ))}
    </div>
  );
};

EmptyState.propTypes = {
  title: PropTypes.string,
  description: PropTypes.string,
  icon: PropTypes.elementType,
  action: PropTypes.node,
  actionText: PropTypes.string,
  onAction: PropTypes.func,
};

export default EmptyState;
